"""SQLite store.

FR-4.3 the per-shipment timeline
FR-6.2  the timeline detail is masked before it is stored
NFR-7   conversations and timelines survive a restart
"""

from __future__ import annotations

import sqlite3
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
    reason_code      TEXT,
    outcome          TEXT,
    outcome_payload  TEXT,
    reminder_sent_at TEXT,
    needs_human      INTEGER NOT NULL DEFAULT 0,
    opted_out        INTEGER NOT NULL DEFAULT 0,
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

CREATE TABLE IF NOT EXISTS writeback (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id  TEXT,
    awb              TEXT NOT NULL,
    action           TEXT NOT NULL,
    idempotency_key  TEXT NOT NULL,
    attempt_no       INTEGER NOT NULL DEFAULT 0,
    status           TEXT NOT NULL,
    response         TEXT,
    at               TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS timeline_event (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    awb     TEXT NOT NULL,
    event   TEXT NOT NULL,
    detail  TEXT NOT NULL DEFAULT '',
    at      TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS timeline_by_awb ON timeline_event (awb, id);

CREATE TABLE IF NOT EXISTS usage (
    conversation_id    TEXT PRIMARY KEY,
    model              TEXT,
    prompt_tokens      INTEGER NOT NULL DEFAULT 0,
    completion_tokens  INTEGER NOT NULL DEFAULT 0,
    cost_inr           REAL NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS pincode_cache (
    pincode      TEXT PRIMARY KEY,
    valid        INTEGER NOT NULL,
    serviceable  INTEGER NOT NULL,
    checked_at   TEXT NOT NULL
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

    def add_timeline(self, awb: str, event: str, detail: str = "") -> None:
        """FR-4.3 append-only. FR-6.2 the detail is masked before it lands."""
        with self._lock:
            self._db.execute(
                "INSERT INTO timeline_event (awb, event, detail, at) VALUES (?,?,?,?)",
                (awb, event, mask(detail), _now()),
            )
            self._db.commit()

    def timeline(self, awb: str) -> list[dict[str, Any]]:
        rows = self._db.execute(
            "SELECT event, detail, at FROM timeline_event WHERE awb = ? ORDER BY id",
            (awb,),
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

    def close(self) -> None:
        self._db.close()
