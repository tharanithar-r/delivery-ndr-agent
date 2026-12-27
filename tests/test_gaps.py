import asyncio
import time

import pytest
from fastapi.testclient import TestClient
from test_eval_hooks import wired  # noqa: F401  the shared harness

from app import main
from app.safety import is_stop
from app.store import Store


def open_conversation(client: TestClient) -> str:
    response = client.post(
        "/api/eval/conversations", json={"awb": "AWB1", "tms_api_key": "test-key"}
    )
    assert response.status_code == 200
    return response.json()["conversation_id"]


# --- FR-2.7 / FR-3.8 the background work actually runs ----------------------


@pytest.mark.anyio
async def test_the_background_work_starts_with_the_server(monkeypatch):
    monkeypatch.delenv("TMS_POLL_KEY", raising=False)
    monkeypatch.delenv("TMS_API_KEY", raising=False)
    monkeypatch.setattr(main, "_store", Store(":memory:"))

    without_key = main._start_background_work()
    assert len(without_key) == 1, "the reminder loop runs without a TMS key"
    for task in without_key:
        task.cancel()

    monkeypatch.setenv("TMS_POLL_KEY", "k")
    monkeypatch.setattr(main, "_clients", {})
    with_key = main._start_background_work()
    assert len(with_key) == 2, "a configured key also starts the NDR poller"
    for task in with_key:
        task.cancel()
    await asyncio.gather(*without_key, *with_key, return_exceptions=True)


def test_a_quiet_conversation_gets_exactly_one_reminder(wired):  # noqa: F811
    client = wired(['{"intent": "unknown", "reply": "Theek hai."}'])
    cid = open_conversation(client)

    later = time.time() + main.REMINDER_IDLE_SECONDS + 60
    assert main.send_due_reminders(now=later) == 1

    roles = [m["role"] for m in main.store().messages(cid)]
    assert roles == ["agent", "agent"], "the opening and the one reminder"
    assert main.send_due_reminders(now=later) == 0, "never a second reminder"

    events = [e["event"] for e in main.store().timeline("AWB1", main.tenant_of("test-key"))]
    assert "REMINDER_SENT" in events


def test_a_conversation_that_was_just_answered_gets_no_reminder(wired):  # noqa: F811
    client = wired(['{"intent": "unknown", "reply": "Theek hai."}'])
    open_conversation(client)

    assert main.send_due_reminders() == 0


def test_a_taken_over_conversation_gets_no_reminder(wired):  # noqa: F811
    client = wired([])
    cid = open_conversation(client)
    client.post(f"/api/conversations/{cid}/takeover")

    assert main.send_due_reminders(now=time.time() + 10_000) == 0


# --- FR-5.4 takeover shows up under the needs-human filter ------------------


def test_takeover_moves_the_conversation_to_needs_human(wired):  # noqa: F811
    client = wired([])
    cid = open_conversation(client)
    client.post(f"/api/conversations/{cid}/takeover")

    row = main.store().conversation(cid)
    assert row["human_takeover"] == 1
    assert row["status"] == "needs_human"

    listed = client.get("/api/conversations", params={"status": "needs_human"}).json()
    assert [c["id"] for c in listed["conversations"]] == [cid]


# --- inbound retries and concurrency ---------------------------------------


def test_a_retried_message_is_not_a_second_turn(wired):  # noqa: F811
    client = wired(['{"intent": "reattempt", "reply": "Kaunsa din?"}'])
    cid = open_conversation(client)

    first = client.post(f"/api/eval/conversations/{cid}/messages", json={"text": "kal subah"})
    second = client.post(f"/api/eval/conversations/{cid}/messages", json={"text": "kal subah"})

    assert first.json() == second.json()
    roles = [m["role"] for m in main.store().messages(cid)]
    assert roles.count("customer") == 1, "the retry did not become a second customer turn"
    assert roles.count("agent") == 2, "the opening and one reply"


@pytest.mark.anyio
async def test_two_messages_at_once_do_not_interleave(wired):  # noqa: F811
    client = wired(
        [
            '{"intent": "reattempt", "reply": "Kaunsa din?", "day_offset": 1, "slot": "morning"}',
            '{"intent": "affirm", "reply": "Done."}',
        ]
    )
    cid = open_conversation(client)

    results = await asyncio.gather(
        main.send_message(cid, main.NewMessage(text="kal subah theek hai")),
        main.send_message(cid, main.NewMessage(text="haan sahi hai")),
    )

    assert all(result["messages"] for result in results)
    roles = [m["role"] for m in main.store().messages(cid)]
    assert roles.count("customer") == 2
    assert main._lock_for(cid) is main._lock_for(cid)
    assert main._lock_for(cid) is not main._lock_for("another")


# --- FR-6.4 opt-out in Tamil ------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "அனுப்ப வேண்டாம்",
        "இனி மெசேஜ் வேண்டாம்",
        "தொடர்பு வேண்டாம்",
        "மெசேஜ் அனுப்பாதீர்கள்",
    ],
)
def test_a_tamil_opt_out_is_caught_without_the_model(text):
    assert is_stop(text) is True


@pytest.mark.parametrize(
    "text",
    [
        "delivery வேண்டாம், திரும்ப அனுப்புங்கள்",
        "பார்சல் வேண்டாம்",
    ],
)
def test_a_tamil_refusal_is_not_an_opt_out(text):
    # D-5 a refusal is an RTO, not a STOP
    assert is_stop(text) is False


# --- schema hygiene ---------------------------------------------------------


def test_the_schema_keeps_no_table_nothing_writes_to():
    store = Store(":memory:")
    tables = {
        row[0] for row in store._db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
    }
    assert "writeback" not in tables
    assert "pincode_cache" not in tables
    assert {"ndr_event", "conversation", "message", "timeline_event", "usage"} <= tables
