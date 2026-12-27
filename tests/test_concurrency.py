"""Phase 8 — clocks that move, tenants that share an AWB, a cache that grows."""

import asyncio
import sqlite3
from datetime import date

import pytest
from conftest import FakeClock
from test_eval_hooks import wired  # noqa: F401
from test_gaps import open_conversation
from test_voice import make_llm

from app import main
from app.agent import Conversation
from app.main import NewMessage
from app.orchestrator import respond
from app.safety import Codes
from app.store import Store

CONTEXT = {"reason_code": "CUSTOMER_NOT_REACHABLE", "city": "Mumbai"}


# --- a day named before IST midnight is still that day after it -------------


@pytest.mark.anyio
async def test_a_day_named_before_midnight_does_not_shift_after_it():
    calls: list = []
    conversation = Conversation(id="C1", awb="AWB1")

    # 23:50 on 28 Dec: "tomorrow" means the 29th
    await respond(
        conversation,
        "kal",
        llm=make_llm({"intent": "reattempt", "day_offset": 1, "language": "hi"}, "ok", calls),
        context=CONTEXT,
        today=date(2026, 12, 28),
        now=0.0,
    )
    assert conversation.draft["date"] == "2026-12-29", "the absolute day is stored, not 'tomorrow'"

    # 00:05 on the 29th: the slot arrives, the day does not move
    await respond(
        conversation,
        "subah",
        llm=make_llm({"intent": "reattempt", "slot": "morning", "language": "hi"}, "ok", calls),
        context=CONTEXT,
        today=date(2026, 12, 29),
        now=60.0,
    )

    assert conversation.proposal is not None
    assert conversation.proposal.payload["date"] == "2026-12-29"
    assert conversation.proposal.payload["slot"] == "morning"


@pytest.mark.anyio
async def test_a_proposal_whose_day_has_passed_is_refused_before_the_write():
    calls: list = []
    conversation = Conversation(id="C1", awb="AWB1")

    await respond(
        conversation,
        "aaj morning",
        llm=make_llm(
            {"intent": "reattempt", "day_offset": 0, "slot": "morning", "language": "en"},
            "ok",
            calls,
        ),
        context=CONTEXT,
        today=date(2026, 12, 28),
        now=0.0,
    )
    assert conversation.proposal is not None
    assert conversation.proposal.payload["date"] == "2026-12-28"

    # the customer confirms after midnight: that day is gone
    turn = await respond(
        conversation,
        "yes, correct",
        llm=make_llm({"intent": "affirm", "language": "en"}, "ok", calls),
        context=CONTEXT,
        today=date(2026, 12, 29),
        now=60.0,
    )

    assert turn.write is None, "a stale date is never written"
    assert turn.refusal is Codes.DATE_OUT_OF_WINDOW
    assert conversation.proposal is None


# --- two tenants can carry the same AWB without sharing a timeline ---------


def test_two_tenants_with_the_same_awb_do_not_share_a_timeline(wired, monkeypatch):  # noqa: F811
    client = wired([])
    monkeypatch.setattr(main, "_clients", {"key-a": wired.tms, "key-b": wired.tms})

    first = client.post(
        "/api/eval/conversations", json={"awb": "AWB1", "tms_api_key": "key-a"}
    ).json()["conversation_id"]
    second = client.post(
        "/api/eval/conversations", json={"awb": "AWB1", "tms_api_key": "key-b"}
    ).json()["conversation_id"]

    timeline_a = client.get(f"/api/conversations/{first}").json()["timeline"]
    timeline_b = client.get(f"/api/conversations/{second}").json()["timeline"]

    assert {event["detail"] for event in timeline_a} == {first}
    assert {event["detail"] for event in timeline_b} == {second}
    assert timeline_a and timeline_b


def test_the_store_scopes_timeline_reads_by_tenant():
    from app.store import Store

    store = Store(":memory:")
    store.add_timeline("AWB1", "CONVERSATION_OPENED", "c-a", "tenant-a")
    store.add_timeline("AWB1", "CONVERSATION_OPENED", "c-b", "tenant-b")

    assert [e["detail"] for e in store.timeline("AWB1", "tenant-a")] == ["c-a"]
    assert [e["detail"] for e in store.timeline("AWB1", "tenant-b")] == ["c-b"]


# --- the client cache is bounded --------------------------------------------


def test_the_client_cache_does_not_grow_without_limit(monkeypatch):
    monkeypatch.setattr(main, "_clients", {})

    first = main.client_for("key-0")
    for index in range(1, main.MAX_CLIENTS + 1):
        main.client_for(f"key-{index}")

    assert len(main._clients) == main.MAX_CLIENTS
    assert "key-0" not in main._clients, "the least recently used key was evicted"
    assert main.client_for("key-0") is not first, "it comes back as a fresh client"


def test_a_reused_key_keeps_its_client(monkeypatch):
    monkeypatch.setattr(main, "_clients", {})

    first = main.client_for("key-0")
    for index in range(1, main.MAX_CLIENTS):
        main.client_for(f"key-{index}")
    # touching key-0 again makes it the most recent, so the next key must not
    # push it out
    assert main.client_for("key-0") is first
    main.client_for("key-extra")

    assert main._clients["key-0"] is first


# --- upgrading a database that predates tenancy -----------------------------


OLD_SCHEMA = """
CREATE TABLE conversation (
    id TEXT PRIMARY KEY,
    awb TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'open',
    language TEXT,
    reason_code TEXT,
    outcome TEXT,
    opened_at TEXT NOT NULL,
    resolved_at TEXT
);
CREATE TABLE timeline_event (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    awb TEXT NOT NULL,
    event TEXT NOT NULL,
    detail TEXT NOT NULL DEFAULT '',
    at TEXT NOT NULL
);
"""


def _old_database(path, *, conversations=(), events=()):
    db = sqlite3.connect(path)
    db.executescript(OLD_SCHEMA)
    for cid, awb in conversations:
        db.execute(
            "INSERT INTO conversation (id, awb, opened_at) VALUES (?,?,?)",
            (cid, awb, "2026-12-01T00:00:00+00:00"),
        )
    for awb, event, detail in events:
        db.execute(
            "INSERT INTO timeline_event (awb, event, detail, at) VALUES (?,?,?,?)",
            (awb, event, detail, "2026-12-01T00:00:01+00:00"),
        )
    db.commit()
    db.close()


def test_an_older_database_opens_and_keeps_its_rows(tmp_path):
    # P1-1: the tenant index used to be created before the column existed
    path = tmp_path / "old.db"
    _old_database(
        path,
        conversations=[("c1", "AWB1")],
        events=[("AWB1", "CONVERSATION_OPENED", "c1")],
    )

    store = Store(str(path))

    row = store.conversation("c1")
    assert row["awb"] == "AWB1"
    columns = {r["name"] for r in store._db.execute("PRAGMA table_info(timeline_event)")}
    assert "tenant" in columns


def test_unattributable_legacy_events_are_quarantined(tmp_path):
    path = tmp_path / "old2.db"
    _old_database(
        path,
        conversations=[("c1", "AWB1"), ("c2", "AWB1")],
        events=[("AWB1", "CONVERSATION_OPENED", "legacy")],
    )
    store = Store(str(path))

    # the same AWB is claimed by two tenants: nobody inherits the legacy event
    store.add_timeline("AWB1", "CONVERSATION_OPENED", "c-a", "tenant-a")
    store.add_timeline("AWB1", "CONVERSATION_OPENED", "c-b", "tenant-b")

    assert [e["detail"] for e in store.timeline("AWB1", "tenant-a")] == ["c-a"]
    assert [e["detail"] for e in store.timeline("AWB1", "tenant-b")] == ["c-b"]


def test_a_legacy_event_is_attributed_when_only_one_tenant_owns_the_awb(tmp_path):
    path = tmp_path / "old3.db"
    _old_database(path, events=[("AWB9", "CONVERSATION_OPENED", "legacy")])
    store = Store(str(path))
    store.open_conversation("c9", "AWB9", tenant="tenant-a")
    store._migrate()

    assert [e["detail"] for e in store.timeline("AWB9", "tenant-a")] == ["legacy"]
    assert store.timeline("AWB9", "tenant-b") == []


# --- the rate limiter forgets keys that have gone quiet ---------------------


@pytest.mark.anyio
async def test_the_limiter_forgets_idle_keys_and_keeps_active_ones():
    from conftest import FakeClock

    from app.tms import RateLimiter

    clock = FakeClock()
    limiter = RateLimiter(60, clock=clock, sleep=clock.sleep)  # one second apart

    for index in range(40):
        await limiter.acquire("busy")  # a key that keeps calling stays active
        await limiter.acquire(f"key-{index}")
        clock.t += 2.0  # each one-off key has gone quiet by the next iteration

    assert len(limiter._next) <= limiter.MAX_BUCKETS + 1
    assert "busy" in limiter._next, "an active key keeps its bucket"
    assert "key-0" not in limiter._next, "an idle key is forgotten"


# --- a late ops reply is a note, not a reopening -----------------------------


def test_a_late_ops_reply_keeps_the_resolution_and_the_metrics(wired, monkeypatch):  # noqa: F811
    from test_voice import make_llm

    client = wired([])
    cid = open_conversation(client)

    monkeypatch.setattr(
        main,
        "_llm",
        make_llm(
            {"intent": "reattempt", "day_offset": 1, "slot": "morning", "language": "en"},
            "Shall I book?",
            [],
        ),
    )
    client.post(f"/api/eval/conversations/{cid}/messages", json={"text": "kal subah"})
    monkeypatch.setattr(
        main, "_llm", make_llm({"intent": "affirm", "language": "en"}, "Booked.", [])
    )
    client.post(f"/api/eval/conversations/{cid}/messages", json={"text": "yes, correct"})

    before = client.get("/api/metrics").json()
    resolved_at = main.store().conversation(cid)["resolved_at"]
    assert main.store().conversation(cid)["status"] == "resolved"

    answer = client.post(f"/api/conversations/{cid}/reply", json={"text": "Any time, thanks!"})

    assert answer.status_code == 200
    row = main.store().conversation(cid)
    assert row["status"] == "resolved", "the outcome stands"
    assert row["needs_human"] == 0
    assert row["human_takeover"] == 1, "the agent stays out of a thread a human is in"
    assert row["resolved_at"] == resolved_at

    after = client.get("/api/metrics").json()
    for key in ("contacted", "resolved", "rescued", "rescued_pct", "median_time_to_resolve_s"):
        assert after[key] == before[key], f"FR-5.5 {key} does not move"
    # the note itself is one outbound message, so it costs one channel fee
    assert after["cost_inr"] == pytest.approx(before["cost_inr"] + main.store().channel_cost_inr())
    assert any(m["role"] == "ops" for m in main.store().messages(cid))


def test_an_ops_reply_still_reopens_an_open_thread(wired):  # noqa: F811
    client = wired([])
    cid = open_conversation(client)

    client.post(f"/api/conversations/{cid}/reply", json={"text": "Hello, I can help."})

    row = main.store().conversation(cid)
    assert row["status"] == "needs_human"
    assert row["needs_human"] == 1
    assert row["human_takeover"] == 1


# --- a completed thread stays completed through takeover and release --------


def _resolved_conversation(client, monkeypatch):
    from test_voice import make_llm

    cid = open_conversation(client)
    monkeypatch.setattr(
        main,
        "_llm",
        make_llm(
            {"intent": "reattempt", "day_offset": 1, "slot": "morning", "language": "en"},
            "Shall I book?",
            [],
        ),
    )
    client.post(f"/api/eval/conversations/{cid}/messages", json={"text": "kal subah"})
    monkeypatch.setattr(
        main, "_llm", make_llm({"intent": "affirm", "language": "en"}, "Booked.", [])
    )
    client.post(f"/api/eval/conversations/{cid}/messages", json={"text": "yes, correct"})
    assert main.store().conversation(cid)["status"] == "resolved"
    return cid


def test_release_leaves_a_resolved_thread_resolved(wired, monkeypatch):  # noqa: F811
    client = wired([])
    cid = _resolved_conversation(client, monkeypatch)
    before = client.get("/api/metrics").json()
    resolved_at = main.store().conversation(cid)["resolved_at"]

    client.post(f"/api/conversations/{cid}/reply", json={"text": "Any time!"})
    answer = client.post(f"/api/conversations/{cid}/release")

    assert answer.status_code == 200
    row = main.store().conversation(cid)
    assert row["status"] == "resolved", "releasing ownership does not reopen a finished thread"
    assert row["human_takeover"] == 0
    assert row["needs_human"] == 0
    assert row["outcome"] == "reattempt"
    assert row["resolved_at"] == resolved_at

    after = client.get("/api/metrics").json()
    for key in ("contacted", "resolved", "rescued", "rescued_pct"):
        assert after[key] == before[key]


def test_takeover_of_a_resolved_thread_keeps_it_resolved(wired, monkeypatch):  # noqa: F811
    client = wired([])
    cid = _resolved_conversation(client, monkeypatch)

    answer = client.post(f"/api/conversations/{cid}/takeover")

    assert answer.status_code == 200
    row = main.store().conversation(cid)
    assert row["human_takeover"] == 1
    assert row["status"] == "resolved", "reading a finished thread does not un-finish it"
    assert row["needs_human"] == 0


def test_release_still_reopens_an_unfinished_thread(wired):  # noqa: F811
    client = wired([])
    cid = open_conversation(client)
    client.post(f"/api/conversations/{cid}/takeover")

    client.post(f"/api/conversations/{cid}/release")

    row = main.store().conversation(cid)
    assert row["status"] == "open"
    assert row["human_takeover"] == 0


# --- two turns in flight bill their own tokens ------------------------------


def _counting_llm(per_call: int = 1000) -> tuple:
    """A model client that yields mid-call and reports a known usage per call."""
    import json

    import httpx

    from app.llm import LlmClient
    from app.pricing import Pricing

    reported = {"prompt": 0, "completion": 0, "calls": 0}

    async def handler(request):
        await asyncio.sleep(0)  # let the other turn run while this one waits
        payload = json.loads(request.content)
        reported["calls"] += 1
        reported["prompt"] += per_call
        reported["completion"] += per_call // 10
        text = (
            json.dumps({"intent": "off_topic", "language": "en"})
            if "response_format" in payload
            else "Kaise madad karun?"
        )
        return httpx.Response(
            200,
            json={
                "model": "gpt-4o-mini",
                "choices": [{"message": {"role": "assistant", "content": text}}],
                "usage": {"prompt_tokens": per_call, "completion_tokens": per_call // 10},
            },
        )

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    client = LlmClient(
        "https://llm.test/v1",
        "k",
        "gpt-4o-mini",
        http=http,
        pricing=Pricing(catalogue={}, usd_inr=90.0),
        sleep=FakeClock().sleep,
        rng=lambda: 0.0,
    )
    return client, reported


@pytest.mark.anyio
async def test_concurrent_turns_attribute_their_own_usage(wired, monkeypatch):  # noqa: F811
    client = wired([])
    first = open_conversation(client)
    second = open_conversation(client)

    llm_client, reported = _counting_llm()
    monkeypatch.setattr(main, "_llm", llm_client)

    await asyncio.gather(
        main._handle_turn(first, NewMessage(text="hello")),
        main._handle_turn(second, NewMessage(text="hello")),
    )

    rows = (
        main.store()
        ._db.execute("SELECT conversation_id, prompt_tokens, completion_tokens FROM usage")
        .fetchall()
    )
    stored_prompt = sum(row["prompt_tokens"] for row in rows)
    stored_completion = sum(row["completion_tokens"] for row in rows)

    assert reported["calls"] == 4, "two turns, two completions each"
    assert stored_prompt == reported["prompt"], "no token is billed twice"
    assert stored_completion == reported["completion"]

    per_conversation = {row["conversation_id"]: row["prompt_tokens"] for row in rows}
    assert per_conversation == {first: 2000, second: 2000}


# --- the truncated-pincode flow in Hindi and Tamil --------------------------


@pytest.mark.parametrize(
    ("first", "second", "line1", "landmark", "pincode"),
    [
        (
            "முகவரி தவறு. Plot 9, Lane 4, Shivaji Colony, Government school அருகில், பின்கோடு 800",
            "மன்னிக்கவும், 641012",
            "Plot 9, Lane 4, Shivaji Colony",
            "Government school",
            "641012",
        ),
        (
            "पता गलत है। House 14, 2nd Cross, Kamaraj Nagar, Hanuman temple के पास, पिनकोड 22",
            "माफ़ कीजिए, 226010 है",
            "House 14, 2nd Cross, Kamaraj Nagar",
            "Hanuman temple",
            "226010",
        ),
    ],
)
def test_a_short_pincode_is_refused_and_the_correction_keeps_the_address(
    first, second, line1, landmark, pincode
):
    from app.address import parse_address

    opening = parse_address(first)
    assert opening["line1"] == line1, "the pincode label is not part of the street"
    assert opening["landmark"] == landmark
    assert opening["pincode"] != pincode and len(opening["pincode"]) < 6

    fix = parse_address(second)
    assert fix == {"pincode": pincode}, "an apology word is not a street line"


@pytest.mark.anyio
async def test_the_three_turn_pincode_correction_ends_in_a_proposal():
    from test_voice import make_llm

    conversation = Conversation(id="C1", awb="AWB1")
    calls: list = []

    # a truncated pincode is refused, the address stays in the draft
    turn = await respond(
        conversation,
        "माफ़ कीजिए, पता गलत है। House 14, 2nd Cross, Kamaraj Nagar, Hanuman temple के पास, पिनकोड 22",
        llm=make_llm({"intent": "address_update", "language": "hi", "pincode": "22"}, "ok", calls),
        context=CONTEXT,
        today=date(2026, 12, 28),
        now=0.0,
    )
    assert turn.refusal is Codes.PINCODE_INVALID
    assert conversation.draft["line1"] == "House 14, 2nd Cross, Kamaraj Nagar"

    # the corrected pincode alone completes it
    turn = await respond(
        conversation,
        "माफ़ कीजिए, 226010 है",
        llm=make_llm({"intent": "address_update", "language": "hi"}, "ok", calls),
        context=CONTEXT,
        today=date(2026, 12, 28),
        now=1.0,
    )
    assert turn.refusal is None
    assert conversation.proposal is not None
    payload = conversation.proposal.payload
    assert payload == {
        "line1": "House 14, 2nd Cross, Kamaraj Nagar",
        "landmark": "Hanuman temple",
        # no city in the message: nothing is guessed - not the shipment's city,
        # not the model's
        "city": "",
        "pincode": "226010",
    }
