"""Two conversations, one shipment.

The phase 2 report reused one AWB across three conversations and saw the
second one claim a booking that was never written. These tests pin the
intended behaviour: one shipment, one booking, and the loser is told the desk
will call - not that it is done.
"""

from test_eval_hooks import wired  # noqa: F401  the shared harness
from test_gaps import open_conversation

from app import main


def test_a_second_booking_on_the_same_awb_conflicts_instead_of_double_booking(wired):  # noqa: F811
    client = wired(
        [
            '{"intent": "reattempt", "day_offset": 1, "slot": "morning", "reply": "ok"}',
            '{"intent": "affirm", "reply": "ok"}',
            '{"intent": "reattempt", "day_offset": 1, "slot": "evening", "reply": "ok"}',
            '{"intent": "affirm", "reply": "ok"}',
        ]
    )

    first = open_conversation(client)
    client.post(f"/api/eval/conversations/{first}/messages", json={"text": "kal subah"})
    booked = client.post(f"/api/eval/conversations/{first}/messages", json={"text": "haan"})
    assert wired.tms.fake.shipment["next_attempt"]["slot"] == "morning"
    assert "Booked" in booked.json()["messages"][0]["text"]

    second = open_conversation(client)
    client.post(f"/api/eval/conversations/{second}/messages", json={"text": "kal shaam"})
    lost = client.post(f"/api/eval/conversations/{second}/messages", json={"text": "haan"})

    assert wired.tms.fake.shipment["next_attempt"]["slot"] == "morning", "the first booking stands"
    assert "delivery team" in lost.json()["messages"][0]["text"], "a holding message, not a booking"

    row = main.store().conversation(second)
    assert row["needs_human"] == 1
    assert row["status"] == "needs_human", "an unwritten booking is not a resolved conversation"
    assert row["outcome"] is None

    events = [e["event"] for e in main.store().timeline("AWB1", main.tenant_of("test-key"))]
    assert "REATTEMPT_CONFLICT" in events

    metrics = client.get("/api/metrics").json()
    assert metrics["rescued"] == 1, "only the conversation that actually wrote counts"


def test_the_same_slot_twice_reconciles_rather_than_conflicting(wired):  # noqa: F811
    client = wired(
        [
            '{"intent": "reattempt", "day_offset": 1, "slot": "morning", "reply": "ok"}',
            '{"intent": "affirm", "reply": "ok"}',
            '{"intent": "reattempt", "day_offset": 1, "slot": "morning", "reply": "ok"}',
            '{"intent": "affirm", "reply": "ok"}',
        ]
    )

    first = open_conversation(client)
    client.post(f"/api/eval/conversations/{first}/messages", json={"text": "kal subah"})
    client.post(f"/api/eval/conversations/{first}/messages", json={"text": "haan"})

    second = open_conversation(client)
    client.post(f"/api/eval/conversations/{second}/messages", json={"text": "kal subah"})
    again = client.post(f"/api/eval/conversations/{second}/messages", json={"text": "haan"})

    assert "Booked" in again.json()["messages"][0]["text"], "the same booking is not an error"
    assert wired.tms.fake.shipment["next_attempt"]["slot"] == "morning"

    timeline = main.store().timeline("AWB1", main.tenant_of("test-key"))
    writes = [e for e in timeline if e["event"].startswith("WRITEBACK_")]
    assert [w["event"] for w in writes] == ["WRITEBACK_APPLIED", "WRITEBACK_RECONCILED"]
