import json
from datetime import date

import httpx
import pytest
from conftest import FakeClock

from app.agent import Conversation
from app.brands import BRANDS, DEFAULT, Brand, config_for
from app.llm import LlmClient
from app.orchestrator import opening_message, respond
from app.pricing import Pricing
from app.safety import Codes
from app.tms import PincodeResult

TODAY = date(2026, 12, 28)
CONTEXT = {"reason_code": "CUSTOMER_NOT_REACHABLE", "city": "Mumbai", "brand": "Plum"}


def make_llm(payload: dict) -> LlmClient:
    def handler(request):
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


COD_ONLY = Brand(
    name="cod-only",
    display_name="Test Brand",
    tone="plain",
    allowed_actions=frozenset({"reattempt", "address_update", "rto", "opt_out"}),
)


def test_every_pilot_brand_has_a_config():
    for name in ("boAt", "Bewakoof", "Plum", "Mamaearth", "Snitch"):
        assert config_for(name).name == name
    assert set(BRANDS) >= {"boAt", "Lenskart Lite", "The Souled Store"}


def test_an_unknown_brand_falls_back_to_the_default():
    assert config_for("A Brand We Never Signed") is DEFAULT
    assert config_for(None) is DEFAULT


@pytest.mark.anyio
async def test_a_brand_that_disallows_prepaid_never_gets_a_prepaid_write(monkeypatch):
    # FR-8.1 allowed actions are a control, not a hint
    monkeypatch.setitem(BRANDS, "cod-only", COD_ONLY)
    context = {"reason_code": "COD_NOT_READY", "city": "Mumbai", "brand": "cod-only"}
    conversation = Conversation(id="C1", awb="AWB1")

    propose_turn = await respond(
        conversation,
        "cash nahi hai, online pay karna hai",
        llm=make_llm({"intent": "prepaid", "reply": "Online pay kar sakte hain. Theek hai?"}),
        context=context,
        today=TODAY,
        now=0.0,
    )
    assert propose_turn.write is None

    confirm = await respond(
        conversation,
        "haan theek hai",
        llm=make_llm({"intent": "affirm", "reply": "Done."}),
        context=context,
        today=TODAY,
        now=1.0,
    )

    assert confirm.write is None
    assert confirm.refusal is Codes.ACTION_NOT_ALLOWED
    assert "Test Brand" in confirm.replies[0]


@pytest.mark.anyio
async def test_a_brand_can_never_refuse_an_opt_out(monkeypatch):
    # C-3 opting out is a legal right, so the brand switch does not apply
    monkeypatch.setitem(
        BRANDS,
        "no-opt-out",
        Brand(
            name="no-opt-out",
            display_name="Test Brand",
            tone="plain",
            allowed_actions=frozenset({"reattempt"}),
        ),
    )
    context = {"reason_code": "CUSTOMER_NOT_REACHABLE", "brand": "no-opt-out"}
    turn = await respond(
        Conversation(id="C1", awb="AWB1"),
        "STOP",
        llm=make_llm({"intent": "unknown", "reply": "?"}),
        context=context,
        today=TODAY,
        now=0.0,
    )

    assert turn.write == ("opt_out", {})


def test_the_opening_falls_back_when_the_brand_does_not_speak_the_language(monkeypatch):
    monkeypatch.setitem(
        BRANDS,
        "en-only",
        Brand(name="en-only", display_name="Test", tone="plain", languages=("en",)),
    )
    conversation = Conversation(id="C1", awb="AWB1", language="ta")

    spoken = opening_message(conversation, {"reason_code": "CUSTOMER_NOT_REACHABLE"})
    fallback = opening_message(
        conversation, {"reason_code": "CUSTOMER_NOT_REACHABLE", "brand": "en-only"}
    )

    assert spoken != fallback, "a Tamil customer of a Tamil brand gets the Tamil opening"
    assert "could not reach you" in fallback


@pytest.mark.anyio
async def test_an_unserviceable_pincode_is_named_in_the_reply():
    # FR-9.1 the customer is told, in so many words, that we do not deliver there
    conversation = Conversation(id="C1", awb="AWB1")
    conversation.draft = {
        "line1": "Flat 302, Shanti Apartments",
        "landmark": "SBI ATM",
        "city": "Mumbai",
        "pincode": "190001",
    }

    async def lookup(pincode: str) -> PincodeResult:
        return PincodeResult(pincode=pincode, valid=True, serviceable=False)

    turn = await respond(
        conversation,
        "address 190001 hai",
        llm=make_llm({"intent": "address_update", "reply": "Theek hai."}),
        context=CONTEXT,
        today=TODAY,
        now=0.0,
        pincode_lookup=lookup,
    )

    assert turn.write is None
    assert turn.refusal is Codes.PINCODE_UNSERVICEABLE
    assert "190001" in turn.replies[0]
    assert "do not deliver" in turn.replies[0]
