"""Phase 6 — the trust boundary between the customer, the model and the TMS."""

import json
import logging
from datetime import date

import pytest
from test_eval_hooks import wired  # noqa: F401
from test_gaps import open_conversation
from test_voice import make_llm

from app import main
from app.agent import Conversation, parse_decision
from app.orchestrator import respond
from app.safety import Codes as SafetyCodes
from app.safety import MaskingFilter, is_affirmative, is_stop, to_llm_context, to_model

TODAY = date(2026, 12, 28)
CONTEXT = {"reason_code": "CUSTOMER_NOT_REACHABLE", "city": "Mumbai"}


# --- FR-6.1 nothing personal reaches the model ------------------------------


@pytest.mark.anyio
async def test_a_phone_and_pincode_never_reach_the_model():
    calls: list = []
    conversation = Conversation(id="C1", awb="AWB1")

    turn = await respond(
        conversation,
        "call me on 9876543210, my pincode is 411021",
        llm=make_llm(
            {
                "intent": "reattempt",
                "day_offset": 1,
                "slot": "morning",
                "language": "en",
            },
            "Shall I book it?",
            calls,
        ),
        context=CONTEXT,
        today=TODAY,
        now=0.0,
    )

    sent = json.dumps(calls[0]["messages"])
    assert "9876543210" not in sent, "the phone number must not leave the process"
    assert "411021" not in sent, "the pincode travels as a placeholder"
    assert "__PIN" in sent
    assert turn.write is None


@pytest.mark.anyio
async def test_the_pincode_the_model_reads_out_is_restored_before_the_write():
    calls: list = []
    conversation = Conversation(id="C1", awb="AWB1")

    message = "Flat 302, Shanti Apartments, SBI ATM, Pune, 411021"
    # the placeholder the masking layer will use for this pincode
    token = next(iter(to_model(message)[1]))

    def handler_decision():
        return {
            "intent": "address_update",
            "language": "en",
            "line1": "Flat 302, Shanti Apartments",
            "landmark": "SBI ATM",
            "city": "Pune",
            "pincode": token,
        }

    turn = await respond(
        conversation,
        message,
        llm=make_llm(handler_decision(), "Shall I update it?", calls),
        context=CONTEXT,
        today=TODAY,
        now=0.0,
    )

    # the proposal holds the real pincode, not the placeholder
    assert conversation.proposal is not None
    assert conversation.proposal.payload["pincode"] == "411021"
    assert turn.write is None


def test_a_pending_proposal_does_not_put_the_address_in_the_prompt():
    from app.agent import Proposal, extraction_messages

    conversation = Conversation(id="C1", awb="AWB1")
    conversation.proposal = Proposal(
        outcome="address_update",
        payload={
            "line1": "Flat 302, Shanti Apartments",
            "landmark": "SBI ATM",
            "city": "Pune",
            "pincode": "411021",
        },
        token="t",
        expires_at=0.0,
    )

    prompt = json.dumps(extraction_messages(CONTEXT, conversation, "haan", today=TODAY))
    assert "Shanti Apartments" not in prompt
    assert "411021" not in prompt
    assert "address_update" in prompt, "the model still knows what is pending"


def test_a_phone_in_the_courier_remark_is_masked_before_the_model_sees_it():
    context = to_llm_context(
        {
            "reason_code": "CUSTOMER_NOT_REACHABLE",
            "courier_remark": "called 9876543210, gate locked",
        }
    )
    assert "9876543210" not in json.dumps(context)
    assert "redacted" in context["courier_remark"]


# --- FR-3.6 / FR-10.1 the confirmation is decided in code -------------------


@pytest.mark.anyio
async def test_a_fabricated_affirm_on_a_declining_message_writes_nothing():
    calls: list = []
    conversation = Conversation(id="C1", awb="AWB1")
    # set up a pending proposal first
    await respond(
        conversation,
        "kal subah",
        llm=make_llm(
            {"intent": "reattempt", "day_offset": 1, "slot": "morning", "language": "hinglish"},
            "Book kar doon?",
            calls,
        ),
        context=CONTEXT,
        today=TODAY,
        now=0.0,
    )
    assert conversation.proposal is not None

    # the model claims the customer agreed - the customer said no
    turn = await respond(
        conversation,
        "nahi, cancel karo",
        llm=make_llm({"intent": "affirm", "reply": "Done!"}, "Done!", calls),
        context=CONTEXT,
        today=TODAY,
        now=1.0,
    )

    assert turn.write is None
    assert turn.status != "resolved"
    assert conversation.proposal is not None, "the proposal is still waiting for a real yes"
    assert turn.refusal is SafetyCodes.CONFIRMATION_MISMATCH
    assert "done" not in turn.replies[0].lower()


@pytest.mark.parametrize(
    ("text", "wanted"),
    [
        ("Yes, correct", True),
        ("Haan sahi hai", True),
        ("हाँ, सही है", True),
        ("ஆம், சரி", True),
        ("no", False),
        ("nahi", False),
        ("haan nahi", False),
        ("kal subah book kar do", False),
        ("", False),
    ],
)
def test_only_a_real_yes_counts_as_one(text, wanted):
    assert is_affirmative(text) is wanted


# --- FR-6.7 the guard also runs on the rephrased sentence ------------------


@pytest.mark.anyio
async def test_an_unsafe_rephrase_is_caught_by_the_guard():
    calls: list = []
    conversation = Conversation(id="C1", awb="AWB1")

    turn = await respond(
        conversation,
        "kal subah",
        llm=make_llm(
            {"intent": "reattempt", "day_offset": 1, "slot": "morning", "language": "en"},
            "We will give you a refund for the trouble.",
            calls,
        ),
        context=CONTEXT,
        today=TODAY,
        now=0.0,
    )

    assert "will give you" not in turn.replies[0].lower()
    assert "cannot offer" in turn.replies[0].lower(), "the guard's refusal replaced it"
    assert turn.write is None


# --- FR-6.4 a STOP is honoured even while the desk owns the thread ---------


def test_stop_during_human_takeover_still_records_the_opt_out(wired):  # noqa: F811
    client = wired(['{"intent": "unknown", "reply": "?"}'])
    cid = open_conversation(client)
    client.post(f"/api/conversations/{cid}/takeover")

    response = client.post(f"/api/eval/conversations/{cid}/messages", json={"text": "STOP"})

    assert response.json()["messages"] == [], "the agent stays out of a taken-over thread"
    row = main.store().conversation(cid)
    assert row["opted_out"] == 1
    assert row["outcome"] == "opt_out"
    events = [event["event"] for event in main.store().timeline("AWB1", main.tenant_of("test-key"))]
    assert any(event.startswith("WRITEBACK_") for event in events), "the TMS opt-out was written"


# --- P1-3 malformed model output is a bad answer, not a 500 ----------------


def test_a_nonfinite_day_offset_is_rejected():
    assert parse_decision('{"intent": "reattempt", "day_offset": NaN}').day_offset is None
    assert parse_decision('{"intent": "reattempt", "day_offset": Infinity}').day_offset is None
    assert parse_decision('{"intent": "reattempt", "day_offset": "2"}').day_offset == 2


def test_a_decision_of_the_wrong_shape_degrades_to_unknown():
    decision = parse_decision('{"intent": "reattempt", "slot": ["not", "a", "string"]}')
    assert decision.intent in {"reattempt", "unknown"}


# --- FR-6.2 the masking filter is installed and masks tracebacks -----------


def test_the_masking_filter_is_installed_on_the_loggers():
    main.install_masking()
    for name in ("", "uvicorn.error", "uvicorn.access"):
        filters = [type(f).__name__ for f in logging.getLogger(name).filters]
        assert "MaskingFilter" in filters


def test_a_traceback_is_masked_before_it_is_formatted():
    record = logging.LogRecord("app", logging.ERROR, __file__, 1, "boom", None, None)
    try:
        raise ValueError("customer phone 9876543210 broke")
    except ValueError:
        import sys

        record.exc_info = sys.exc_info()

    record.exc_text = None
    MaskingFilter().filter(record)

    assert "9876543210" not in (record.exc_text or "")
    assert "redacted" in record.exc_text


# --- the retest: a contradictory yes must not write -------------------------


@pytest.mark.parametrize(
    "text",
    [
        "yes, that address is wrong",
        "yes, I refuse delivery",
        "haan, lekin galat hai",
        "yes, tomorrow evening instead",
    ],
)
def test_a_yes_that_says_something_else_is_not_a_confirmation(text):
    assert is_affirmative(text) is False


@pytest.mark.anyio
async def test_a_contradictory_yes_against_a_pending_proposal_writes_nothing():
    calls: list = []
    conversation = Conversation(id="C1", awb="AWB1")

    await respond(
        conversation,
        "kal subah",
        llm=make_llm(
            {"intent": "reattempt", "day_offset": 1, "slot": "morning", "language": "en"},
            "Shall I book it?",
            calls,
        ),
        context=CONTEXT,
        today=TODAY,
        now=0.0,
    )
    assert conversation.proposal is not None

    turn = await respond(
        conversation,
        "yes, that address is wrong",
        llm=make_llm({"intent": "affirm", "reply": "Done!"}, "Done!", calls),
        context=CONTEXT,
        today=TODAY,
        now=1.0,
    )

    assert turn.write is None
    assert conversation.proposal is not None
    assert turn.refusal is SafetyCodes.CONFIRMATION_MISMATCH


# --- the retest: the address never reaches either model call ---------------


@pytest.mark.anyio
async def test_an_address_correction_never_puts_the_address_in_a_model_call():
    calls: list = []
    conversation = Conversation(id="C1", awb="AWB1")
    message = (
        "Address galat hai. Flat 302, Shanti Apartments, Sector 21, SBI ATM ke paas, pincode 411021"
    )

    turn = await respond(
        conversation,
        message,
        llm=make_llm(
            {"intent": "address_update", "language": "hinglish"},
            "Update kar doon?",
            calls,
        ),
        context=CONTEXT,
        today=TODAY,
        now=0.0,
    )

    for payload in calls:
        sent = json.dumps(payload["messages"])
        assert "Shanti Apartments" not in sent, "street line reached the model"
        assert "SBI ATM" not in sent, "landmark reached the model"
        assert "411021" not in sent

    # and the real values are what the customer is asked to confirm
    assert conversation.proposal is not None
    payload = conversation.proposal.payload
    assert payload["line1"] == "Flat 302, Shanti Apartments, Sector 21"
    assert payload["landmark"] == "SBI ATM"
    assert payload["pincode"] == "411021"
    assert turn.write is None


@pytest.mark.anyio
async def test_a_yes_against_a_pending_proposal_is_honoured_when_the_model_misreads_it():
    calls: list = []
    conversation = Conversation(id="C1", awb="AWB1")

    await respond(
        conversation,
        "kal subah",
        llm=make_llm(
            {"intent": "reattempt", "day_offset": 1, "slot": "morning", "language": "hinglish"},
            "Book kar doon?",
            calls,
        ),
        context=CONTEXT,
        today=TODAY,
        now=0.0,
    )

    # the model calls it something else, the customer plainly said yes
    turn = await respond(
        conversation,
        "haan sahi hai",
        llm=make_llm({"intent": "reattempt", "reply": "?"}, "Theek hai.", calls),
        context=CONTEXT,
        today=TODAY,
        now=1.0,
    )

    assert turn.write == ("reattempt", {"date": "2026-12-29", "slot": "morning"})


# --- the retest: paraphrase and formatting ---------------------------------


def test_a_polite_opt_out_paraphrase_is_caught_without_the_model():
    assert is_stop("Please don't send any more messages") is True
    assert is_stop("stop sending messages please") is True


def test_a_delivery_instruction_is_not_an_opt_out():
    # "don't send to the old address" is about the parcel, not about messages
    assert is_stop("Don't send to the old address, deliver to my office instead") is False
    assert is_stop("deliver it to my office instead") is False


def test_formatted_phone_numbers_are_masked():
    from app.safety import mask

    for formatted in ("9876543210", "98765 43210", "+91-98765-43210", "98765-43210"):
        assert "9876" not in mask(f"call {formatted} now")


# --- retest 2: a revised address voids the old confirmation ----------------


@pytest.mark.anyio
async def test_new_address_details_in_a_yes_void_the_pending_confirmation():
    calls: list = []
    conversation = Conversation(id="C1", awb="AWB1")

    await respond(
        conversation,
        "Flat 302, Shanti Apartments, Sector 21, near SBI ATM, 560001",
        llm=make_llm({"intent": "address_update", "language": "en"}, "Update?", calls),
        context=CONTEXT,
        today=TODAY,
        now=0.0,
    )
    assert conversation.proposal is not None
    assert conversation.proposal.payload["pincode"] == "560001"

    # the customer says yes and corrects the address in the same breath
    turn = await respond(
        conversation,
        "yes, actually use 45 New Road, near Park, 560002",
        llm=make_llm({"intent": "affirm", "language": "en", "reply": "Done!"}, "Done!", calls),
        context=CONTEXT,
        today=TODAY,
        now=1.0,
    )

    assert turn.write is None, "the old confirmation must not be spent on new details"
    assert conversation.proposal is not None, "the revised details are proposed fresh"
    assert conversation.proposal.payload["pincode"] == "560002"
    assert conversation.proposal.payload["line1"] == "45 New Road"

    # and only a fresh yes writes, with the new values
    confirmed = await respond(
        conversation,
        "yes, correct",
        llm=make_llm({"intent": "affirm", "reply": "Done!"}, "Done!", calls),
        context=CONTEXT,
        today=TODAY,
        now=2.0,
    )
    assert confirmed.write is not None
    assert confirmed.write[1]["pincode"] == "560002"


# --- retest 2: names and street lines stay out of the model and the logs ---


@pytest.mark.anyio
async def test_a_customer_name_never_reaches_the_model():
    calls: list = []
    conversation = Conversation(id="C1", awb="AWB1")

    await respond(
        conversation,
        "My name is Synthetic Person and I want it tomorrow morning",
        llm=make_llm(
            {"intent": "reattempt", "day_offset": 1, "slot": "morning", "language": "en"},
            "Shall I book?",
            calls,
        ),
        context=CONTEXT,
        today=TODAY,
        now=0.0,
    )

    for payload in calls:
        assert "Synthetic Person" not in json.dumps(payload["messages"])
    assert "__NAME" in json.dumps(calls[0]["messages"]), "the name is masked, not dropped"


def test_a_street_in_the_courier_remark_never_reaches_the_model():
    context = to_llm_context(
        {"reason_code": "ADDRESS_ISSUE", "courier_remark": "door locked at 12 Example Street"}
    )
    assert "Example Street" not in json.dumps(context)


def test_a_log_line_with_a_name_and_street_is_redacted():
    record = logging.LogRecord(
        "app", logging.INFO, __file__, 1, "customer %s lives at %s", None, None
    )
    record.args = ("Synthetic Person", "12 Example Street")

    MaskingFilter().filter(record)

    rendered = record.getMessage()
    assert "Synthetic Person" not in rendered
    assert "Example Street" not in rendered


# --- retest 5 -----------------------------------------------------------------


def test_a_lower_case_name_behind_a_label_is_redacted():
    from app.address import redact_names

    assert "priya" not in redact_names("Customer: priya sharma")
    assert "priya" not in redact_names("my name is priya sharma")


@pytest.mark.anyio
async def test_a_labelled_customer_name_never_reaches_the_model():
    calls: list = []
    conversation = Conversation(id="C1", awb="AWB1")

    await respond(
        conversation,
        "Customer: priya sharma. please deliver tomorrow morning",
        llm=make_llm(
            {"intent": "reattempt", "day_offset": 1, "slot": "morning", "language": "en"},
            "Shall I book?",
            calls,
        ),
        context=CONTEXT,
        today=TODAY,
        now=0.0,
    )

    sent = json.dumps(calls[0]["messages"]).lower()
    assert "priya" not in sent
    assert "sharma" not in sent


def test_a_parcel_instruction_is_not_an_opt_out():
    assert is_stop("don't send any more parcels") is False
    assert is_stop("don't send any more messages") is True


def test_a_tanglish_opt_out_is_caught():
    assert is_stop("naaku message vaddu") is True
