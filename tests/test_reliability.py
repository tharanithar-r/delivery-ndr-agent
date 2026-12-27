"""Phase 7 — what happens when the model or the TMS stops answering."""

import httpx
import pytest
from conftest import FakeClock, make_client
from test_eval_hooks import wired  # noqa: F401
from test_gaps import open_conversation
from test_tms_write import FakeTms

from app import main
from app.llm import LlmClient, LlmError
from app.pricing import Pricing
from app.tms import TmsError


def failing_llm(clock) -> LlmClient:
    def handler(request):
        raise httpx.ReadTimeout("model timed out", request=request)

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return LlmClient(
        "https://llm.test/v1",
        "k",
        "gpt-4o-mini",
        http=http,
        pricing=Pricing(catalogue={}, usd_inr=90.0),
        sleep=clock.sleep,
        rng=lambda: 0.0,
        max_attempts=2,
    )


@pytest.mark.anyio
async def test_a_transport_failure_from_the_model_is_an_llm_error():
    # P1-1: it used to escape as a raw httpx exception and 500 the turn
    client = failing_llm(FakeClock())

    with pytest.raises(LlmError):
        await client.complete([{"role": "user", "content": "hi"}])


def test_a_model_outage_answers_with_the_holding_message(wired, monkeypatch):  # noqa: F811
    client = wired([])
    cid = open_conversation(client)
    monkeypatch.setattr(main, "_llm", failing_llm(FakeClock()))

    response = client.post(f"/api/eval/conversations/{cid}/messages", json={"text": "hello"})

    assert response.status_code == 200, "a dead model must not 500 the turn"
    assert "delivery team" in response.json()["messages"][0]["text"]


def test_a_model_outage_hands_the_thread_to_the_desk(wired, monkeypatch):  # noqa: F811
    client = wired([])
    cid = open_conversation(client)
    monkeypatch.setattr(main, "_llm", failing_llm(FakeClock()))

    client.post(f"/api/eval/conversations/{cid}/messages", json={"text": "hello"})

    row = main.store().conversation(cid)
    assert row["needs_human"] == 1
    assert row["status"] == "needs_human", "status and flag move together"

    listed = client.get("/api/conversations", params={"status": "needs_human"}).json()
    assert [c["id"] for c in listed["conversations"]] == [cid]

    # and the reminder loop leaves a handed-off thread alone
    assert main.send_due_reminders(now=10**10) == 0


def test_the_holding_message_is_in_the_transcript(wired, monkeypatch):  # noqa: F811
    client = wired([])
    cid = open_conversation(client)
    monkeypatch.setattr(main, "_llm", failing_llm(FakeClock()))

    response = client.post(f"/api/eval/conversations/{cid}/messages", json={"text": "hello"})
    sent = response.json()["messages"][0]["text"]

    stored = [m["text"] for m in main.store().messages(cid)]
    assert sent in stored, "the console must show what the customer was told"


def _readback_fails(tms, *, fail_posts: bool):
    reads = {"n": 0}

    def handler(request):
        if request.method == "GET":
            reads["n"] += 1
            if reads["n"] > 1:
                # the pre-read works; every read-back after it times out
                raise httpx.ReadTimeout("read-back timed out", request=request)
        if request.method == "POST" and fail_posts:
            tms.handler(request)  # let the fake apply it, then lose the answer
            raise httpx.ReadTimeout("write answer lost", request=request)
        return tms.handler(request)

    return handler


@pytest.mark.anyio
async def test_a_failed_readback_still_writes_once_with_one_key():
    # P1-3: the write lands, the answer is lost, the read-back times out too
    tms = FakeTms()
    tms.seed("A1")
    client = make_client(_readback_fails(tms, fail_posts=False), max_attempts=2)

    result = await client.reattempt("A1", "2026-12-28", "morning")

    assert result.status in {"applied", "reconciled"}
    keys = {post.headers["idempotency-key"] for post in tms.posts}
    assert len(keys) == 1, "a retry after an uncertain write never changes the key"
    assert tms.events("A1").count("REATTEMPT_SCHEDULED") == 1, "one booking, not two"


@pytest.mark.anyio
async def test_when_nothing_can_be_confirmed_it_raises_a_typed_error():
    tms = FakeTms()
    tms.seed("A1")
    client = make_client(_readback_fails(tms, fail_posts=True), max_attempts=2)

    with pytest.raises(TmsError):
        await client.reattempt("A1", "2026-12-28", "morning")

    keys = {post.headers["idempotency-key"] for post in tms.posts}
    assert len(keys) == 1
    assert tms.events("A1").count("REATTEMPT_SCHEDULED") == 1


def test_an_outage_handoff_clears_when_the_agent_answers_again(wired, monkeypatch):  # noqa: F811
    from test_voice import make_llm

    client = wired([])
    cid = open_conversation(client)
    monkeypatch.setattr(main, "_llm", failing_llm(FakeClock()))
    client.post(f"/api/eval/conversations/{cid}/messages", json={"text": "hello"})
    assert main.store().conversation(cid)["status"] == "needs_human"

    # the model is back and the turn is answered normally
    monkeypatch.setattr(
        main, "_llm", make_llm({"intent": "off_topic", "language": "en"}, "Kaise madad karun?", [])
    )
    client.post(f"/api/eval/conversations/{cid}/messages", json={"text": "hi again"})

    row = main.store().conversation(cid)
    assert row["needs_human"] == 0, "the handoff clears itself on a good turn"
    assert row["status"] == "open"
    assert row["handoff_reason"] is None


def test_a_resolved_thread_carries_no_handoff_flag(wired, monkeypatch):  # noqa: F811
    from test_voice import make_llm

    client = wired([])
    cid = open_conversation(client)
    monkeypatch.setattr(main, "_llm", failing_llm(FakeClock()))
    client.post(f"/api/eval/conversations/{cid}/messages", json={"text": "hello"})

    # it recovers, proposes, and the customer confirms
    monkeypatch.setattr(
        main,
        "_llm",
        make_llm(
            {"intent": "reattempt", "day_offset": 1, "slot": "morning", "language": "en"},
            "Shall I book it?",
            [],
        ),
    )
    client.post(f"/api/eval/conversations/{cid}/messages", json={"text": "kal subah"})

    monkeypatch.setattr(
        main, "_llm", make_llm({"intent": "affirm", "language": "en"}, "Booked.", [])
    )
    client.post(f"/api/eval/conversations/{cid}/messages", json={"text": "yes, correct"})

    row = main.store().conversation(cid)
    assert row["status"] == "resolved"
    assert row["needs_human"] == 0, "status and flag cannot disagree"
    assert row["handoff_reason"] is None


def test_an_abuse_handoff_is_not_cleared_by_a_later_reply(wired, monkeypatch):  # noqa: F811
    from test_voice import make_llm

    client = wired([])
    cid = open_conversation(client)
    monkeypatch.setattr(
        main, "_llm", make_llm({"intent": "abuse", "language": "en"}, "Understood.", [])
    )
    client.post(f"/api/eval/conversations/{cid}/messages", json={"text": "you idiots"})
    assert main.store().conversation(cid)["status"] == "needs_human"

    monkeypatch.setattr(
        main, "_llm", make_llm({"intent": "off_topic", "language": "en"}, "Sure.", [])
    )
    client.post(f"/api/eval/conversations/{cid}/messages", json={"text": "sorry"})

    row = main.store().conversation(cid)
    assert row["needs_human"] == 1, "an abuse handoff waits for a person"
    assert row["status"] == "needs_human"


def test_an_abuse_handoff_survives_an_outage_and_a_recovery(wired, monkeypatch):  # noqa: F811
    from test_voice import make_llm

    client = wired([])
    cid = open_conversation(client)

    monkeypatch.setattr(
        main, "_llm", make_llm({"intent": "abuse", "language": "en"}, "Understood.", [])
    )
    client.post(f"/api/eval/conversations/{cid}/messages", json={"text": "you idiots"})
    assert main.store().conversation(cid)["handoff_reason"] == "abuse"

    # the model then fails: the reason must not be rewritten to "outage"
    monkeypatch.setattr(main, "_llm", failing_llm(FakeClock()))
    client.post(f"/api/eval/conversations/{cid}/messages", json={"text": "hello?"})
    assert main.store().conversation(cid)["handoff_reason"] == "abuse"

    # and when it recovers, the desk still owns the thread
    monkeypatch.setattr(
        main, "_llm", make_llm({"intent": "off_topic", "language": "en"}, "Sure.", [])
    )
    client.post(f"/api/eval/conversations/{cid}/messages", json={"text": "sorry"})

    row = main.store().conversation(cid)
    assert row["handoff_reason"] == "abuse"
    assert row["needs_human"] == 1
    assert row["status"] == "needs_human"


def test_a_conflict_handoff_survives_an_outage_and_a_recovery(wired, monkeypatch):  # noqa: F811
    from test_voice import make_llm

    client = wired([])
    cid = open_conversation(client)
    # someone already booked a different slot on this parcel
    wired.tms.fake.shipment["next_attempt"] = {"date": "2026-12-29", "slot": "evening"}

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
    monkeypatch.setattr(main, "_llm", make_llm({"intent": "affirm", "language": "en"}, "Done.", []))
    client.post(f"/api/eval/conversations/{cid}/messages", json={"text": "yes, correct"})
    assert main.store().conversation(cid)["handoff_reason"] == "conflict"

    monkeypatch.setattr(main, "_llm", failing_llm(FakeClock()))
    client.post(f"/api/eval/conversations/{cid}/messages", json={"text": "hello?"})
    assert main.store().conversation(cid)["handoff_reason"] == "conflict"

    monkeypatch.setattr(
        main, "_llm", make_llm({"intent": "off_topic", "language": "en"}, "Sure.", [])
    )
    client.post(f"/api/eval/conversations/{cid}/messages", json={"text": "ok"})

    row = main.store().conversation(cid)
    assert row["handoff_reason"] == "conflict"
    assert row["needs_human"] == 1
    assert row["status"] == "needs_human"


# --- a thread with the desk gets no automated proposal and no write ---------


def _hand_off_by_abuse(client, monkeypatch, cid):
    from test_voice import make_llm

    monkeypatch.setattr(
        main, "_llm", make_llm({"intent": "abuse", "language": "en"}, "Understood.", [])
    )
    client.post(f"/api/eval/conversations/{cid}/messages", json={"text": "you idiots"})
    assert main.store().conversation(cid)["handoff_reason"] == "abuse"


def test_an_abuse_handoff_blocks_an_automated_write(wired, monkeypatch):  # noqa: F811
    from test_voice import make_llm

    client = wired([])
    cid = open_conversation(client)
    _hand_off_by_abuse(client, monkeypatch, cid)

    # the customer now supplies a full address and even confirms it
    monkeypatch.setattr(
        main, "_llm", make_llm({"intent": "address_update", "language": "en"}, "Update?", [])
    )
    answer = client.post(
        f"/api/eval/conversations/{cid}/messages",
        json={"text": "Flat 1, Park Street, Pune, 411001"},
    )
    assert answer.json()["messages"] == [], "the desk owns this thread"

    monkeypatch.setattr(main, "_llm", make_llm({"intent": "affirm", "language": "en"}, "Done.", []))
    client.post(f"/api/eval/conversations/{cid}/messages", json={"text": "yes, correct"})

    row = main.store().conversation(cid)
    assert row["status"] == "needs_human"
    assert row["needs_human"] == 1
    assert row["handoff_reason"] == "abuse"
    assert row["outcome"] is None, "nothing was written"
    assert wired.tms.fake.shipment["address"]["line1"] == "108, Civil Lines"


def test_a_conflict_handoff_blocks_an_automated_write(wired, monkeypatch):  # noqa: F811
    from test_voice import make_llm

    client = wired([])
    cid = open_conversation(client)
    wired.tms.fake.shipment["next_attempt"] = {"date": "2026-12-29", "slot": "evening"}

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
    monkeypatch.setattr(main, "_llm", make_llm({"intent": "affirm", "language": "en"}, "Done.", []))
    client.post(f"/api/eval/conversations/{cid}/messages", json={"text": "yes, correct"})
    assert main.store().conversation(cid)["handoff_reason"] == "conflict"

    # any later automated turn is refused while the desk holds it
    answer = client.post(
        f"/api/eval/conversations/{cid}/messages", json={"text": "Flat 1, Park, 411001"}
    )
    assert answer.json()["messages"] == []
    assert main.store().conversation(cid)["status"] == "needs_human"


def test_a_stop_is_still_honoured_on_a_handed_off_thread(wired, monkeypatch):  # noqa: F811
    client = wired([])
    cid = open_conversation(client)
    _hand_off_by_abuse(client, monkeypatch, cid)

    answer = client.post(f"/api/eval/conversations/{cid}/messages", json={"text": "STOP"})

    assert answer.json()["messages"] == []
    row = main.store().conversation(cid)
    assert row["opted_out"] == 1
    assert row["outcome"] == "opt_out", "the opt-out still reaches the TMS"
    assert row["status"] == "opted_out"


def test_an_operator_can_release_a_handed_off_thread(wired, monkeypatch):  # noqa: F811
    from test_voice import make_llm

    client = wired([])
    cid = open_conversation(client)
    _hand_off_by_abuse(client, monkeypatch, cid)

    released = client.post(f"/api/conversations/{cid}/release")

    assert released.status_code == 200
    row = main.store().conversation(cid)
    assert row["status"] == "open"
    assert row["needs_human"] == 0
    assert row["handoff_reason"] is None
    events = [event["event"] for event in main.store().timeline("AWB1", main.tenant_of("test-key"))]
    assert "RELEASED_TO_AGENT" in events

    # and the agent answers again
    monkeypatch.setattr(
        main, "_llm", make_llm({"intent": "off_topic", "language": "en"}, "Sure.", [])
    )
    answer = client.post(f"/api/eval/conversations/{cid}/messages", json={"text": "hello"})
    assert answer.json()["messages"][0]["text"] == "Sure."


def test_an_opted_out_thread_cannot_be_released(wired, monkeypatch):  # noqa: F811
    client = wired([])
    cid = open_conversation(client)
    _hand_off_by_abuse(client, monkeypatch, cid)
    client.post(f"/api/eval/conversations/{cid}/messages", json={"text": "STOP"})

    assert client.post(f"/api/conversations/{cid}/release").status_code == 409


# --- an opt-out is written once --------------------------------------------


def counting_writes(monkeypatch):
    """Count the TMS writes that actually leave the process."""
    seen: list[str] = []
    real = main.apply_write

    async def wrapper(client, awb, outcome, payload):
        seen.append(outcome)
        return await real(client, awb, outcome, payload)

    monkeypatch.setattr(main, "apply_write", wrapper)
    return seen


def test_a_second_opt_out_phrase_does_not_write_again(wired, monkeypatch):  # noqa: F811
    client = wired([])
    cid = open_conversation(client)
    _hand_off_by_abuse(client, monkeypatch, cid)
    writes = counting_writes(monkeypatch)

    client.post(f"/api/eval/conversations/{cid}/messages", json={"text": "STOP"})
    client.post(f"/api/eval/conversations/{cid}/messages", json={"text": "mat bhejo"})

    assert writes.count("opt_out") == 1, "one opt-out, one write"


def test_an_opt_out_whose_write_failed_is_retried_on_the_next_stop(wired, monkeypatch):  # noqa: F811
    from app.tms import TmsError

    client = wired([])
    cid = open_conversation(client)
    _hand_off_by_abuse(client, monkeypatch, cid)

    state = {"fail": True, "writes": 0}
    real = main.apply_write

    async def flaky(client_, awb, outcome, payload):
        if outcome == "opt_out":
            state["writes"] += 1
            if state["fail"]:
                raise TmsError(500, "INTERNAL", "tms down")
        return await real(client_, awb, outcome, payload)

    monkeypatch.setattr(main, "apply_write", flaky)

    client.post(f"/api/eval/conversations/{cid}/messages", json={"text": "STOP"})
    row = main.store().conversation(cid)
    assert row["opted_out"] == 1
    assert row["outcome"] is None, "the write did not land"

    state["fail"] = False
    client.post(f"/api/eval/conversations/{cid}/messages", json={"text": "mat bhejo"})

    assert state["writes"] == 2, "the second STOP is the retry"
    assert main.store().conversation(cid)["outcome"] == "opt_out"


# --- a failed opt-out says nothing, and the same STOP can retry it ----------


def test_a_failed_stop_says_nothing_and_the_same_text_retries_it(wired, monkeypatch):  # noqa: F811
    from app.tms import TmsError

    client = wired([])
    cid = open_conversation(client)

    state = {"fail": True, "writes": 0}
    real = main.apply_write

    async def flaky(client_, awb, outcome, payload):
        if outcome == "opt_out":
            state["writes"] += 1
            if state["fail"]:
                raise TmsError(500, "INTERNAL", "tms down")
        return await real(client_, awb, outcome, payload)

    monkeypatch.setattr(main, "apply_write", flaky)

    before = len([m for m in main.store().messages(cid) if m["role"] == "agent"])
    first = client.post(f"/api/eval/conversations/{cid}/messages", json={"text": "STOP"})

    assert first.json()["messages"] == [], "an opting-out customer hears nothing"
    assert "call you" not in first.text, "no callback promise after an opt-out"
    row = main.store().conversation(cid)
    assert row["opted_out"] == 1
    assert row["outcome"] is None, "the write is still pending"
    assert row["needs_human"] == 1, "the desk can chase the failed opt-out"
    after = len([m for m in main.store().messages(cid) if m["role"] == "agent"])
    assert after == before, "nothing was said to the customer"

    # the very same STOP, inside the replay window, gets a fresh attempt
    state["fail"] = False
    second = client.post(f"/api/eval/conversations/{cid}/messages", json={"text": "STOP"})

    assert second.json()["messages"] == []
    assert state["writes"] == 2, "an unanswered turn is not replayed"
    row = main.store().conversation(cid)
    assert row["outcome"] == "opt_out"
    assert row["status"] == "opted_out"
    assert row["needs_human"] == 0, "the handoff ends when the opt-out lands"
    assert row["handoff_reason"] is None


def test_a_successful_opt_out_clears_the_writeback_handoff(wired, monkeypatch):  # noqa: F811
    from app.tms import TmsError

    client = wired([])
    cid = open_conversation(client)
    _hand_off_by_abuse(client, monkeypatch, cid)

    state = {"fail": True}
    real = main.apply_write

    async def flaky(client_, awb, outcome, payload):
        if outcome == "opt_out" and state["fail"]:
            raise TmsError(500, "INTERNAL", "tms down")
        return await real(client_, awb, outcome, payload)

    monkeypatch.setattr(main, "apply_write", flaky)

    client.post(f"/api/eval/conversations/{cid}/messages", json={"text": "STOP"})
    row = main.store().conversation(cid)
    assert row["needs_human"] == 1 and row["handoff_reason"] == "abuse"

    state["fail"] = False
    client.post(f"/api/eval/conversations/{cid}/messages", json={"text": "mat bhejo"})

    row = main.store().conversation(cid)
    assert row["outcome"] == "opt_out"
    assert row["status"] == "opted_out"
    assert row["needs_human"] == 0
    assert row["handoff_reason"] is None


# --- a failed opt-out is owed work: it must sit in the human queue ----------


def flaky_opt_out(monkeypatch, state):
    real = main.apply_write

    async def flaky(client_, awb, outcome, payload):
        if outcome == "opt_out":
            state["writes"] += 1
            if state["fail"]:
                from app.tms import TmsError

                raise TmsError(500, "INTERNAL", "tms down")
        return await real(client_, awb, outcome, payload)

    monkeypatch.setattr(main, "apply_write", flaky)


def test_a_failed_opt_out_during_takeover_stays_in_the_human_queue(wired, monkeypatch):  # noqa: F811
    client = wired([])
    cid = open_conversation(client)
    client.post(f"/api/conversations/{cid}/takeover")

    state = {"fail": True, "writes": 0}
    flaky_opt_out(monkeypatch, state)

    answer = client.post(f"/api/eval/conversations/{cid}/messages", json={"text": "STOP"})

    assert answer.json()["messages"] == [], "nothing is said to an opting-out customer"
    row = main.store().conversation(cid)
    assert row["opted_out"] == 1
    assert row["outcome"] is None, "the write is still owed"
    assert row["status"] == "needs_human", "the console filter must find it"
    assert row["needs_human"] == 1
    assert row["handoff_reason"] == "writeback"

    listed = client.get("/api/conversations", params={"status": "needs_human"}).json()
    assert cid in [c["id"] for c in listed["conversations"]]

    # and an operator cannot release a thread the customer opted out of
    assert client.post(f"/api/conversations/{cid}/release").status_code == 409


def test_a_pending_opt_out_survives_a_restart_and_is_still_retryable(wired, monkeypatch):  # noqa: F811
    client = wired([])
    cid = open_conversation(client)
    client.post(f"/api/conversations/{cid}/takeover")

    state = {"fail": True, "writes": 0}
    flaky_opt_out(monkeypatch, state)
    client.post(f"/api/eval/conversations/{cid}/messages", json={"text": "STOP"})

    # a restart loses every in-memory session
    main._sessions.clear()
    state["fail"] = False
    client.post(f"/api/eval/conversations/{cid}/messages", json={"text": "mat bhejo"})

    assert state["writes"] == 2, "the retry went out after the restart"
    row = main.store().conversation(cid)
    assert row["outcome"] == "opt_out"
    assert row["status"] == "opted_out"
    assert row["needs_human"] == 0
    assert row["handoff_reason"] is None


def test_an_opted_out_thread_never_messages_again_after_release_attempts(wired, monkeypatch):  # noqa: F811
    from test_voice import make_llm

    client = wired([])
    cid = open_conversation(client)
    state = {"fail": False, "writes": 0}
    flaky_opt_out(monkeypatch, state)
    client.post(f"/api/eval/conversations/{cid}/messages", json={"text": "STOP"})
    assert main.store().conversation(cid)["outcome"] == "opt_out"

    # nothing an operator does brings the agent back
    client.post(f"/api/conversations/{cid}/takeover")
    assert client.post(f"/api/conversations/{cid}/release").status_code == 409

    monkeypatch.setattr(
        main, "_llm", make_llm({"intent": "off_topic", "language": "en"}, "Sure.", [])
    )
    answer = client.post(f"/api/eval/conversations/{cid}/messages", json={"text": "hello?"})
    assert answer.json()["messages"] == []


# --- an opted-out customer is never messaged, by the agent or by hand -------


def test_an_ops_reply_cannot_message_an_opted_out_customer(wired, monkeypatch):  # noqa: F811
    client = wired([])
    cid = open_conversation(client)
    state = {"fail": False, "writes": 0}
    flaky_opt_out(monkeypatch, state)
    client.post(f"/api/eval/conversations/{cid}/messages", json={"text": "STOP"})
    assert main.store().conversation(cid)["outcome"] == "opt_out"

    answer = client.post(f"/api/conversations/{cid}/reply", json={"text": "Sorry to bother you"})

    assert answer.status_code == 409
    row = main.store().conversation(cid)
    assert row["opted_out"] == 1
    assert row["status"] == "opted_out", "the refused reply must not change the status"
    ops = [m for m in main.store().messages(cid) if m["role"] == "ops"]
    assert ops == [], "no message was stored"


def test_an_ops_reply_cannot_message_a_pending_opt_out(wired, monkeypatch):  # noqa: F811
    client = wired([])
    cid = open_conversation(client)
    state = {"fail": True, "writes": 0}
    flaky_opt_out(monkeypatch, state)
    client.post(f"/api/eval/conversations/{cid}/messages", json={"text": "STOP"})

    row = main.store().conversation(cid)
    assert row["opted_out"] == 1 and row["outcome"] is None, "the opt-out is still owed"

    answer = client.post(f"/api/conversations/{cid}/reply", json={"text": "We will call you"})

    assert answer.status_code == 409
    assert [m for m in main.store().messages(cid) if m["role"] == "ops"] == []
    assert main.store().conversation(cid)["needs_human"] == 1, "still in the human queue"


def test_a_takeover_cannot_overwrite_the_opted_out_status(wired, monkeypatch):  # noqa: F811
    client = wired([])
    cid = open_conversation(client)
    state = {"fail": False, "writes": 0}
    flaky_opt_out(monkeypatch, state)
    client.post(f"/api/eval/conversations/{cid}/messages", json={"text": "STOP"})

    assert client.post(f"/api/conversations/{cid}/takeover").status_code == 409
    assert main.store().conversation(cid)["status"] == "opted_out"


def test_a_blank_operator_reply_is_rejected_before_any_change(wired):  # noqa: F811
    client = wired([])
    cid = open_conversation(client)

    for blank in ("", "   ", "\n\t "):
        answer = client.post(f"/api/conversations/{cid}/reply", json={"text": blank})
        assert answer.status_code == 422

    row = main.store().conversation(cid)
    assert row["human_takeover"] == 0, "a rejected reply does not take the thread over"
    assert [m for m in main.store().messages(cid) if m["role"] == "ops"] == []


def test_a_repeated_stop_does_not_replay_the_confirmation(wired, monkeypatch):  # noqa: F811
    client = wired([])
    cid = open_conversation(client)
    state = {"fail": False, "writes": 0}
    flaky_opt_out(monkeypatch, state)

    first = client.post(f"/api/eval/conversations/{cid}/messages", json={"text": "STOP"})
    second = client.post(f"/api/eval/conversations/{cid}/messages", json={"text": "STOP"})

    assert first.json()["messages"], "the customer is told once"
    assert second.json()["messages"] == [], "and not told again inside the replay window"
    assert state["writes"] == 1, "still one opt-out write"
