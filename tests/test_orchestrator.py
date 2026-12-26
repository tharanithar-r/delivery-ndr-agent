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
    calls: list = []
    llm = make_llm(
        {
            "intent": "reattempt",
            "day_offset": 1,
            "slot": "morning",
            "reply": "Kal subah theek hai?",
        },
        calls,
    )
    conversation = Conversation(id="C1", awb="AWB1")

    turn = await respond(
        conversation, "kal subah bhej do", llm=llm, context=CONTEXT, today=TODAY, now=0.0
    )

    assert turn.replies == ["Kal subah theek hai?"]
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
