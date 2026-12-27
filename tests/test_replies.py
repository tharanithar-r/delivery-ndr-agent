"""The words must match what actually happened.

A model that never saw the validator will happily promise "we will schedule
it" about a Sunday, or say "confirmed" when nothing was written. These tests
feed it exactly that kind of reply and assert the customer never hears it.
"""

import json
from datetime import date

import httpx
import pytest
from conftest import FakeClock

from app.agent import Conversation, Decision, route_decision
from app.llm import LlmClient
from app.orchestrator import respond
from app.pricing import Pricing
from app.safety import Codes

SATURDAY = date(2026, 12, 26)
MONDAY = date(2026, 12, 28)
CONTEXT = {"reason_code": "CUSTOMER_NOT_REACHABLE", "city": "Mumbai"}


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


CLAIMS_SUCCESS = "Sure, we will schedule the delivery for tomorrow morning."


@pytest.mark.anyio
@pytest.mark.parametrize("language", ["en", "hi", "hinglish", "ta"])
async def test_a_rejected_sunday_never_claims_success(language):
    # the P0 from the phase 2 report: Saturday clock, "tomorrow" is a Sunday
    conversation = Conversation(id="C1", awb="AWB1", language=language)

    turn = await respond(
        conversation,
        "please deliver tomorrow morning",
        llm=make_llm(
            {
                "intent": "reattempt",
                "reply": CLAIMS_SUCCESS,
                "day_offset": 1,
                "slot": "morning",
            }
        ),
        context=CONTEXT,
        today=SATURDAY,
        now=0.0,
    )

    reply = turn.replies[0]
    assert turn.write is None
    assert turn.refusal is Codes.DATE_IS_SUNDAY
    assert turn.decision is not None
    assert CLAIMS_SUCCESS not in reply
    assert "schedule" not in reply.lower()
    assert "27 Dec" in reply, "the refused day is named"
    assert "28 Dec" in reply, "and so is the alternative"


@pytest.mark.anyio
async def test_a_weekday_request_asks_for_confirmation_not_confirmation():
    conversation = Conversation(id="C1", awb="AWB1")

    turn = await respond(
        conversation,
        "Monday morning works",
        llm=make_llm(
            {
                "intent": "reattempt",
                "reply": "Done, booking confirmed for Monday morning!",
                "day_offset": 0,
                "slot": "morning",
            }
        ),
        context=CONTEXT,
        today=MONDAY,
        now=0.0,
    )

    assert turn.write is None
    assert "confirm" in turn.replies[0].lower()
    assert "28 Dec" in turn.replies[0]


@pytest.mark.anyio
async def test_a_confirmed_write_says_what_was_written():
    conversation = Conversation(id="C1", awb="AWB1", language="hinglish")

    await respond(
        conversation,
        "kal subah",
        llm=make_llm({"intent": "reattempt", "reply": "ok", "day_offset": 1, "slot": "morning"}),
        context=CONTEXT,
        today=MONDAY,
        now=0.0,
    )
    turn = await respond(
        conversation,
        "haan",
        llm=make_llm({"intent": "affirm", "reply": "Thank you, all set."}),
        context=CONTEXT,
        today=MONDAY,
        now=1.0,
    )

    assert turn.write is not None
    assert turn.write[0] == "reattempt"
    assert "29 Dec" in turn.replies[0]
    assert "subah" in turn.replies[0]


@pytest.mark.anyio
async def test_a_five_digit_pincode_asks_for_six_digits():
    # the P1 from the report: the write was withheld but the customer was thanked
    conversation = Conversation(id="C1", awb="AWB1")
    conversation.draft = {
        "line1": "Flat 302, Shanti Apartments",
        "landmark": "SBI ATM",
        "city": "Mumbai",
        "pincode": "40001",
    }

    turn = await respond(
        conversation,
        "the pincode is 40001",
        llm=make_llm({"intent": "address_update", "reply": "Thank you, noted!"}),
        context=CONTEXT,
        today=MONDAY,
        now=0.0,
    )

    reply = turn.replies[0]
    assert turn.write is None
    assert turn.refusal is Codes.PINCODE_INVALID
    assert "40001" in reply
    assert "six" in reply.lower()
    assert "noted" not in reply.lower()


@pytest.mark.anyio
async def test_an_affirm_with_no_proposal_never_claims_a_booking():
    conversation = Conversation(id="C1", awb="AWB1")

    turn = await respond(
        conversation,
        "yes",
        llm=make_llm({"intent": "affirm", "reply": "Booked! See you tomorrow."}),
        context=CONTEXT,
        today=MONDAY,
        now=0.0,
    )

    assert turn.write is None
    assert turn.refusal is Codes.CONFIRMATION_REQUIRED
    assert "booked" not in turn.replies[0].lower()


def test_every_template_exists_in_every_language():
    from string import Formatter

    from app.replies import SLOT_WORDS, TEMPLATES, say

    languages = {"en", "hi", "hinglish", "ta", "tanglish"}
    for key, table in TEMPLATES.items():
        assert set(table) == languages, f"{key} is missing a language"
        for language in languages:
            fields = {name: "X" for _, name, _, _ in Formatter().parse(table[language]) if name}
            assert say(key, language, **fields).strip()

    assert set(SLOT_WORDS) == languages
    for language in languages:
        assert set(SLOT_WORDS[language]) == {"morning", "afternoon", "evening"}


def test_route_decision_stays_pure_for_a_refused_date():
    # no proposal is minted when the date is refused
    conversation = Conversation(id="C1", awb="AWB1")
    turn = route_decision(
        conversation,
        Decision(intent="reattempt", day_offset=1, slot="morning", reply=CLAIMS_SUCCESS),
        today=SATURDAY,
        now=0.0,
    )

    assert conversation.proposal is None
    assert turn.write is None
    assert turn.refusal is Codes.DATE_IS_SUNDAY
