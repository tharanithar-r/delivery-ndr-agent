"""SQLite store.

FR-4.3 the per-shipment timeline
FR-6.2  the timeline detail is masked before it is stored
NFR-7   conversations and timelines survive a restart
"""

from __future__ import annotations

import json
import os
import sqlite3
import statistics
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .safety import mask

SCHEMA = """
CREATE TABLE IF NOT EXISTS ndr_event (
    awb             TEXT PRIMARY KEY,
    ndr_id          TEXT NOT NULL,
    brand           TEXT,
    reason_code     TEXT NOT NULL,
    courier_remark  TEXT,
    attempt_no      INTEGER,
    attempted_at    TEXT,
    payment_mode    TEXT,
    cod_amount      INTEGER,
    city            TEXT,
    language_hint   TEXT,
    ingested_at     TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS conversation (
    id               TEXT PRIMARY KEY,
    awb              TEXT NOT NULL,
    status           TEXT NOT NULL,
    language         TEXT,
    tenant           TEXT,
    brand            TEXT,
    reason_code      TEXT,
    outcome          TEXT,
    outcome_payload  TEXT,
    reminder_sent_at TEXT,
    needs_human      INTEGER NOT NULL DEFAULT 0,
    handoff_reason   TEXT,
    human_takeover   INTEGER NOT NULL DEFAULT 0,
    opted_out        INTEGER NOT NULL DEFAULT 0,
    reminder_sent    INTEGER NOT NULL DEFAULT 0,
    api_key          TEXT,
    context          TEXT,
    proposal         TEXT,
    draft            TEXT,
    opened_at        TEXT NOT NULL,
    resolved_at      TEXT
);

CREATE TABLE IF NOT EXISTS message (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id  TEXT NOT NULL,
    role             TEXT NOT NULL,
    text             TEXT NOT NULL,
    at               TEXT NOT NULL,
    language         TEXT,
    guard_verdict    TEXT
);

CREATE TABLE IF NOT EXISTS timeline_event (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant  TEXT NOT NULL DEFAULT '',
    awb     TEXT NOT NULL,
    event   TEXT NOT NULL,
    detail  TEXT NOT NULL DEFAULT '',
    at      TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS message_by_conversation ON message (conversation_id, id);

CREATE TABLE IF NOT EXISTS usage (
    conversation_id    TEXT PRIMARY KEY,
    model              TEXT,
    prompt_tokens      INTEGER NOT NULL DEFAULT 0,
    completion_tokens  INTEGER NOT NULL DEFAULT 0,
    cost_inr           REAL NOT NULL DEFAULT 0
);
"""

NDR_COLUMNS = (
    "awb",
    "ndr_id",
    "brand",
    "reason_code",
    "courier_remark",
    "attempt_no",
    "attempted_at",
    "payment_mode",
    "cod_amount",
    "city",
    "language_hint",
    "ingested_at",
)


# FR-5.6 the flat per-message channel cost. The brief does not name a rate, so
# this is a documented default that deployment can override.
DEFAULT_CHANNEL_COST_INR = 0.10


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class Store:
    """One SQLite connection, shared by the API and the background poller."""

    def __init__(self, path: str = ":memory:") -> None:
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        with self._lock:
            self._db.executescript(SCHEMA)
            self._migrate()
            self._db.commit()

    def _migrate(self) -> None:
        """Add columns that a database created by an earlier phase lacks."""
        wanted = {
            "human_takeover": "INTEGER NOT NULL DEFAULT 0",
            "reminder_sent": "INTEGER NOT NULL DEFAULT 0",
            "api_key": "TEXT",
            "context": "TEXT",
            "proposal": "TEXT",
            "draft": "TEXT",
            "handoff_reason": "TEXT",
            "brand": "TEXT",
            "tenant": "TEXT",
        }
        present = {row["name"] for row in self._db.execute("PRAGMA table_info(conversation)")}
        for column, ddl in wanted.items():
            if column not in present:
                self._db.execute(f"ALTER TABLE conversation ADD COLUMN {column} {ddl}")
        timeline_columns = {
            row["name"] for row in self._db.execute("PRAGMA table_info(timeline_event)")
        }
        if timeline_columns and "tenant" not in timeline_columns:
            self._db.execute(
                "ALTER TABLE timeline_event ADD COLUMN tenant TEXT NOT NULL DEFAULT ''"
            )
        if timeline_columns:
            # an old database has the table but not the column, so the index is
            # created here rather than in the schema script
            self._db.execute(
                "CREATE INDEX IF NOT EXISTS timeline_by_tenant_awb "
                "ON timeline_event (tenant, awb, id)"
            )
            # FR-4.3 legacy events are attributed only where the AWB belongs to
            # exactly one tenant; anything else stays quarantined and unread
            self._db.execute(
                """UPDATE timeline_event
                      SET tenant = (
                            SELECT c.tenant FROM conversation c
                             WHERE c.awb = timeline_event.awb AND c.tenant IS NOT NULL
                          )
                    WHERE tenant = ''
                      AND (
                            SELECT COUNT(DISTINCT c.tenant) FROM conversation c
                             WHERE c.awb = timeline_event.awb AND c.tenant IS NOT NULL
                          ) = 1"""
            )
        if "brand" not in present:
            # FR-5.2 the brand filter needs its own column; older rows keep it
            # in the session context
            self._db.execute(
                """UPDATE conversation
                      SET brand = json_extract(context, '$.brand')
                    WHERE brand IS NULL AND context IS NOT NULL"""
            )
        self._db.commit()

    def record_ndr(self, row: dict[str, Any]) -> bool:
        """FR-2.7 store an NDR once. Returns True when it is new."""
        values = [row.get(column) for column in NDR_COLUMNS]
        values[-1] = values[-1] or _now()
        placeholders = ",".join("?" for _ in NDR_COLUMNS)
        with self._lock:
            cursor = self._db.execute(
                f"INSERT OR IGNORE INTO ndr_event ({','.join(NDR_COLUMNS)}) "
                f"VALUES ({placeholders})",
                values,
            )
            self._db.commit()
            return cursor.rowcount == 1

    def ndr(self, awb: str) -> dict[str, Any] | None:
        row = self._db.execute("SELECT * FROM ndr_event WHERE awb = ?", (awb,)).fetchone()
        return dict(row) if row else None

    def add_timeline(self, awb: str, event: str, detail: str = "", tenant: str = "") -> None:
        """FR-4.3 append-only. FR-6.2 the detail is masked before it lands."""
        with self._lock:
            self._db.execute(
                "INSERT INTO timeline_event (tenant, awb, event, detail, at) VALUES (?,?,?,?,?)",
                (tenant, awb, event, mask(detail), _now()),
            )
            self._db.commit()

    def timeline(self, awb: str, tenant: str = "") -> list[dict[str, Any]]:
        """FR-4.3 one shipment's events, scoped to the tenant that owns it.

        Two TMS keys can carry the same AWB, and their timelines must not mix.
        A row that predates tenancy and cannot be attributed to one tenant
        stays quarantined rather than showing up in everyone's history.
        """
        rows = self._db.execute(
            """SELECT event, detail, at FROM timeline_event
                WHERE awb = ? AND tenant = ?
                ORDER BY id""",
            (awb, tenant),
        ).fetchall()
        return [dict(row) for row in rows]

    def add_usage(
        self,
        conversation_id: str,
        model: str,
        prompt_tokens: int,
        completion_tokens: int,
        cost_inr: float,
    ) -> None:
        """FR-5.6 accumulate tokens and cost for one conversation."""
        with self._lock:
            self._db.execute(
                """INSERT INTO usage
                       (conversation_id, model, prompt_tokens, completion_tokens, cost_inr)
                   VALUES (?,?,?,?,?)
                   ON CONFLICT(conversation_id) DO UPDATE SET
                       model = excluded.model,
                       prompt_tokens = prompt_tokens + excluded.prompt_tokens,
                       completion_tokens = completion_tokens + excluded.completion_tokens,
                       cost_inr = cost_inr + excluded.cost_inr""",
                (conversation_id, model, prompt_tokens, completion_tokens, cost_inr),
            )
            self._db.commit()

    def usage(self, conversation_id: str) -> dict[str, Any] | None:
        row = self._db.execute(
            "SELECT * FROM usage WHERE conversation_id = ?", (conversation_id,)
        ).fetchone()
        return dict(row) if row else None

    def open_conversation(
        self,
        conversation_id: str,
        awb: str,
        *,
        language: str | None = None,
        reason_code: str | None = None,
        brand: str | None = None,
        tenant: str | None = None,
        status: str = "open",
    ) -> None:
        """FR-5.1 the console lists conversations out of this table."""
        with self._lock:
            self._db.execute(
                """INSERT OR IGNORE INTO conversation
                       (id, awb, status, language, brand, tenant, reason_code, opened_at)
                   VALUES (?,?,?,?,?,?,?,?)""",
                (conversation_id, awb, status, language, brand, tenant, reason_code, _now()),
            )
            self._db.commit()

    def add_message(
        self,
        conversation_id: str,
        role: str,
        text: str,
        *,
        language: str | None = None,
        guard_verdict: str | None = None,
    ) -> None:
        """FR-5.3 the transcript."""
        with self._lock:
            self._db.execute(
                """INSERT INTO message
                       (conversation_id, role, text, at, language, guard_verdict)
                   VALUES (?,?,?,?,?,?)""",
                (conversation_id, role, text, _now(), language, guard_verdict),
            )
            self._db.commit()

    def take_over(self, conversation_id: str) -> bool:
        """FR-5.4 claim a conversation for the ops desk.

        Atomic: the row only changes if nobody had taken it yet, so two
        operators clicking at once cannot both log a takeover. Returns True
        when this call is the one that took it.
        """
        with self._lock:
            # a thread that already reached its outcome stays resolved: an
            # operator reading or answering it does not un-finish it
            cursor = self._db.execute(
                """UPDATE conversation
                      SET human_takeover = 1,
                          needs_human = CASE WHEN status = 'resolved' THEN 0 ELSE 1 END,
                          status = CASE WHEN status = 'resolved' THEN 'resolved'
                                        ELSE 'needs_human' END
                    WHERE id = ? AND human_takeover = 0""",
                (conversation_id,),
            )
            self._db.commit()
            return cursor.rowcount > 0

    def update_conversation(self, conversation_id: str, **fields: Any) -> None:
        allowed = {
            "status",
            "outcome",
            "needs_human",
            "opted_out",
            "human_takeover",
            "resolved_at",
            "handoff_reason",
        }
        updates = {k: v for k, v in fields.items() if k in allowed}
        if not updates:
            return
        assignments = ", ".join(f"{column} = ?" for column in updates)
        with self._lock:
            self._db.execute(
                f"UPDATE conversation SET {assignments} WHERE id = ?",
                (*updates.values(), conversation_id),
            )
            self._db.commit()

    def mark_resolved(self, conversation_id: str) -> None:
        """FR-5.5 stamp the moment the conversation reached an outcome."""
        with self._lock:
            self._db.execute(
                "UPDATE conversation SET resolved_at = ? WHERE id = ? AND resolved_at IS NULL",
                (_now(), conversation_id),
            )
            self._db.commit()

    def metrics(self) -> dict[str, Any]:
        """FR-5.5 contacted, resolved, rescued share, time to resolve, Rs per rescue."""
        row = self._db.execute(
            """SELECT COUNT(*) AS contacted,
                      SUM(CASE WHEN outcome IS NOT NULL THEN 1 ELSE 0 END) AS resolved,
                      SUM(CASE WHEN outcome IN ('reattempt','address_update','prepaid')
                               THEN 1 ELSE 0 END) AS rescued
               FROM conversation"""
        ).fetchone()
        contacted = row["contacted"] or 0
        rescued = row["rescued"] or 0

        spans = [
            (
                datetime.fromisoformat(span["resolved_at"])
                - datetime.fromisoformat(span["opened_at"])
            ).total_seconds()
            for span in self._db.execute(
                "SELECT opened_at, resolved_at FROM conversation WHERE resolved_at IS NOT NULL"
            )
        ]
        model_cost = self._db.execute(
            "SELECT COALESCE(SUM(cost_inr), 0) AS total FROM usage"
        ).fetchone()["total"]

        # FR-5.6 the flat per-message channel cost rides on top of the model
        # spend: every message we send costs the same, whatever the model used
        sent = self._db.execute(
            "SELECT COUNT(*) AS n FROM message WHERE role IN ('agent', 'ops')"
        ).fetchone()["n"]
        channel_cost = sent * self.channel_cost_inr()
        cost = model_cost + channel_cost

        return {
            "contacted": contacted,
            "resolved": row["resolved"] or 0,
            "rescued": rescued,
            "rescued_pct": round(100 * rescued / contacted, 1) if contacted else 0.0,
            "median_time_to_resolve_s": round(statistics.median(spans), 1) if spans else None,
            "cost_inr": round(cost, 4),
            "model_cost_inr": round(model_cost, 4),
            "channel_cost_inr": round(channel_cost, 4),
            "cost_per_rescue_inr": round(cost / rescued, 4) if rescued else None,
        }

    def channel_cost_inr(self) -> float:
        """FR-5.6 flat cost per outbound message, in rupees.

        Configurable, because it is a commercial rate rather than a fact: set
        CHANNEL_COST_INR to whatever the channel actually charges per message.
        """
        try:
            return float(os.environ.get("CHANNEL_COST_INR", DEFAULT_CHANNEL_COST_INR))
        except ValueError:
            return DEFAULT_CHANNEL_COST_INR

    def save_session(
        self,
        conversation_id: str,
        *,
        api_key: str | None,
        context: dict[str, Any],
        proposal: dict[str, Any] | None,
        status: str,
        language: str | None,
        outcome: str | None,
        needs_human: bool,
        opted_out: bool,
        reminder_sent: bool,
        draft: dict[str, Any] | None = None,
        handoff_reason: str | None = None,
    ) -> None:
        """NFR-7 persist the live session so a restart mid-conversation survives.

        A free-tier host can restart between two eval hook calls; without this
        the pending proposal and the caller's TMS key would be gone.
        """
        with self._lock:
            self._db.execute(
                """UPDATE conversation SET
                       api_key = ?, context = ?, proposal = ?, status = ?, language = ?,
                       outcome = ?, needs_human = ?, opted_out = ?, reminder_sent = ?,
                       draft = ?, handoff_reason = ?
                   WHERE id = ?""",
                (
                    api_key,
                    json.dumps(context, ensure_ascii=False),
                    json.dumps(proposal, ensure_ascii=False) if proposal else None,
                    status,
                    language,
                    outcome,
                    int(needs_human),
                    int(opted_out),
                    int(reminder_sent),
                    json.dumps(draft, ensure_ascii=False) if draft else None,
                    handoff_reason,
                    conversation_id,
                ),
            )
            self._db.commit()

    def conversations(
        self,
        *,
        status: str | None = None,
        reason_code: str | None = None,
        outcome: str | None = None,
        language: str | None = None,
        brand: str | None = None,
        q: str | None = None,
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        """FR-5.1 live list, FR-5.2 filters."""
        clauses: list[str] = []
        params: list[Any] = []
        for column, value in (
            ("status", status),
            ("reason_code", reason_code),
            ("outcome", outcome),
            ("language", language),
            ("brand", brand),
        ):
            if value:
                clauses.append(f"{column} = ?")
                params.append(value)
        if q:
            clauses.append("awb LIKE ?")
            params.append(f"%{q}%")
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        rows = self._db.execute(
            f"SELECT * FROM conversation {where} ORDER BY opened_at DESC LIMIT ?",
            (*params, limit),
        ).fetchall()
        return [dict(row) for row in rows]

    def brands(self) -> list[str]:
        """The brands actually present in the table, for the console filter."""
        rows = self._db.execute(
            "SELECT DISTINCT brand FROM conversation WHERE brand IS NOT NULL AND brand != ''"
        ).fetchall()
        return [row[0] for row in rows]

    def conversation(self, conversation_id: str) -> dict[str, Any] | None:
        row = self._db.execute(
            "SELECT * FROM conversation WHERE id = ?", (conversation_id,)
        ).fetchone()
        return dict(row) if row else None

    def messages(self, conversation_id: str) -> list[dict[str, Any]]:
        rows = self._db.execute(
            "SELECT role, text, at, language, guard_verdict FROM message "
            "WHERE conversation_id = ? ORDER BY id",
            (conversation_id,),
        ).fetchall()
        return [dict(row) for row in rows]

    def close(self) -> None:
        self._db.close()
