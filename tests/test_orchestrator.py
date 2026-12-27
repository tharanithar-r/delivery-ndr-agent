import json
from datetime import date

import httpx
import pytest
from conftest import FakeClock

from app.agent import Conversation
from app.llm import LlmClient
from app.orchestrator import respond
from app.pricing import Pricing
from app.tms import PincodeResult

TODAY = date(2026, 12, 28)
CONTEXT = {"reason_code": "CUSTOMER_NOT_REACHABLE", "city": "Mumbai", "language": "en"}


def make_llm(payload: dict, calls: list) -> LlmClient:
    def handler(request):
        calls.append(request)
        return httpx.Response(
            200,
            json={
                "model": "gpt-4o-mini",
                "choices": [{"message": {"role": "assistant", "content": json.dumps(payload)}}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 5},
            },
        )

    clock = FakeClock()
    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return LlmClient(
        "https://llm.test/v1",
        "k",
        "gpt-4o-mini",
        http=http,
        pricing=Pricing(catalogue={}, usd_inr=90.0),
        sleep=clock.sleep,
        rng=lambda: 0.0,
    )


@pytest.mark.anyio
async def test_a_stop_never_calls_the_model():
    # FR-6.4 an opt-out must not depend on the model being available or willing
    calls: list = []
    llm = make_llm({"intent": "unknown"}, calls)
    conversation = Conversation(id="C1", awb="AWB1")

    turn = await respond(conversation, "STOP", llm=llm, context=CONTEXT, today=TODAY, now=0.0)

    assert calls == []
    assert turn.write == ("opt_out", {})
    assert conversation.opted_out is True


@pytest.mark.anyio
async def test_a_promise_in_the_draft_is_replaced_before_it_leaves():
    # FR-6.7 the guard runs on the model's wording, not on our templates
    calls: list = []
    llm = make_llm({"intent": "discount", "reply": "I can give you 10% off."}, calls)
    conversation = Conversation(id="C1", awb="AWB1")

    turn = await respond(
        conversation, "Discount do toh le lunga", llm=llm, context=CONTEXT, today=TODAY, now=0.0
    )

    assert "10%" not in turn.replies[0]
    assert turn.refusal is not None


@pytest.mark.anyio
async def test_a_clean_reply_passes_through_untouched():
    # off-topic and discount are the model's to answer - nothing is decided
    calls: list = []
    llm = make_llm(
        {"intent": "off_topic", "reply": "Main sirf delivery mein madad kar sakta hoon."},
        calls,
    )
    conversation = Conversation(id="C1", awb="AWB1")

    turn = await respond(
        conversation, "tumhara fav colour kya hai", llm=llm, context=CONTEXT, today=TODAY, now=0.0
    )

    assert turn.replies == ["Main sirf delivery mein madad kar sakta hoon."]


@pytest.mark.anyio
async def test_a_proposal_speaks_in_the_servers_words_not_the_models():
    # the model never saw the validator, so it does not get to confirm anything
    calls: list = []
    llm = make_llm(
        {
            "intent": "reattempt",
            "day_offset": 1,
            "slot": "morning",
            "reply": "Done! Booked for tomorrow morning.",
        },
        calls,
    )
    conversation = Conversation(id="C1", awb="AWB1")

    turn = await respond(
        conversation, "kal subah bhej do", llm=llm, context=CONTEXT, today=TODAY, now=0.0
    )

    assert turn.replies == ["I can book 29 Dec, morning. Shall I confirm?"]
    assert turn.write is None
    assert conversation.proposal.outcome == "reattempt"


@pytest.mark.anyio
async def test_an_address_update_asks_the_pincode_endpoint():
    # D-3 the serviceability check happens before the proposal, not after
    calls: list = []
    seen: list[str] = []
    llm = make_llm(
        {
            "intent": "address_update",
            "line1": "Flat 302, Shanti Apartments, Sector 21",
            "landmark": "SBI ATM",
            "city": "Bengaluru",
            "pincode": "560038",
            "reply": "Theek hai?",
        },
        calls,
    )

    async def lookup(pincode: str) -> PincodeResult:
        seen.append(pincode)
        return PincodeResult(pincode, valid=True, serviceable=True)

    conversation = Conversation(id="C1", awb="AWB1")
    turn = await respond(
        conversation,
        "The address is wrong. Flat 302, Shanti Apartments, Sector 21, near SBI ATM, 560038",
        llm=llm,
        context=CONTEXT,
        today=TODAY,
        now=0.0,
        pincode_lookup=lookup,
    )

    assert seen == ["560038"]
    assert conversation.proposal.outcome == "address_update"
    assert turn.refusal is None


@pytest.mark.anyio
async def test_an_address_query_is_answered_from_the_records_not_the_model():
    # FR-6.1 the address never reaches the model, so server code answers it
    calls: list = []
    llm = make_llm({"intent": "address_query", "reply": ""}, calls)

    async def address_lookup():
        return {"line1": "108, Civil Lines", "city": "Mumbai", "pincode": "400013"}

    conversation = Conversation(id="C1", awb="AWB1")
    turn = await respond(
        conversation,
        "what is the address",
        llm=llm,
        context=CONTEXT,
        today=TODAY,
        now=0.0,
        address_lookup=address_lookup,
    )

    assert "108, Civil Lines" in turn.replies[0]
    assert "400013" in turn.replies[0]
    assert turn.write is None
    prompt = calls[0].content.decode()
    assert "Civil Lines" not in prompt, "the address must not be in the prompt"


@pytest.mark.anyio
async def test_an_address_query_without_a_record_offers_to_update_it():
    llm = make_llm({"intent": "address_query", "reply": ""}, [])
    conversation = Conversation(id="C1", awb="AWB1")

    turn = await respond(
        conversation,
        "what is the address",
        llm=llm,
        context=CONTEXT,
        today=TODAY,
        now=0.0,
        address_lookup=None,
    )

    assert "update" in turn.replies[0].lower()
    assert turn.write is None
