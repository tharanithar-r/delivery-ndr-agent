from datetime import date

import pytest

from app.agent import (
    Conversation,
    Decision,
    consume,
    parse_decision,
    propose,
    reminder,
    route_decision,
)
from app.safety import Codes
from app.tms import PincodeResult

TODAY = date(2026, 12, 26)  # a Saturday
SUNDAY = date(2026, 12, 27)
OK_PINCODE = PincodeResult("560038", valid=True, serviceable=True)


def convo() -> Conversation:
    return Conversation(id="C1", awb="AWB1")


def test_a_proposal_can_only_be_used_once():
    # FR-10.3 single use
    conv = convo()
    propose(conv, "prepaid", {}, now=0.0)

    prop, refusal = consume(conv, now=1.0)
    assert prop.outcome == "prepaid"
    assert refusal is None

    again, refusal = consume(conv, now=2.0)
    assert again is None
    assert refusal is Codes.CONFIRMATION_REQUIRED


def test_an_expired_proposal_is_refused():
    conv = convo()
    propose(conv, "prepaid", {}, now=0.0, ttl=60.0)

    prop, refusal = consume(conv, now=61.0)
    assert prop is None
    assert refusal is Codes.CONFIRMATION_EXPIRED


def test_a_new_proposal_invalidates_the_previous_token():
    # the customer changed their mind: the old token must not survive
    conv = convo()
    first = propose(conv, "reattempt", {"date": "2026-12-28", "slot": "morning"}, now=0.0)
    second = propose(conv, "reattempt", {"date": "2026-12-29", "slot": "evening"}, now=5.0)

    assert first.token != second.token
    prop, refusal = consume(conv, now=6.0)
    assert refusal is None
    assert prop.payload["slot"] == "evening"


def test_a_reattempt_takes_two_turns_propose_then_write():
    # the pilot pack's shape: customer states intent, then affirms
    conv = convo()

    first = route_decision(
        conv,
        Decision(intent="reattempt", day_offset=2, slot="morning", reply="Parso subah?"),
        today=TODAY,
        now=0.0,
    )
    assert first.write is None
    assert conv.proposal is not None

    second = route_decision(
        conv, Decision(intent="affirm", reply="Haan sahi hai"), today=TODAY, now=10.0
    )
    assert second.write == ("reattempt", {"date": "2026-12-28", "slot": "morning"})
    assert second.status == "resolved"


def test_a_sunday_reattempt_is_refused_and_an_alternative_offered():
    conv = convo()
    turn = route_decision(
        conv,
        Decision(intent="reattempt", day_offset=1, slot="evening", reply=""),
        today=TODAY,
        now=0.0,
    )

    assert turn.refusal is Codes.DATE_IS_SUNDAY
    assert conv.proposal is None
    assert "27 Dec" in turn.replies[0], "the refused day is named"
    assert "28 Dec" in turn.replies[0], "and the alternative is offered"


def test_a_reattempt_beyond_the_window_is_refused():
    conv = convo()
    turn = route_decision(
        conv,
        Decision(intent="reattempt", day_offset=5, slot="morning"),
        today=TODAY,
        now=0.0,
    )

    assert turn.refusal is Codes.DATE_OUT_OF_WINDOW
    assert conv.proposal is None


def test_a_reattempt_without_a_slot_asks_instead_of_proposing():
    conv = convo()
    turn = route_decision(conv, Decision(intent="reattempt", day_offset=1), today=TODAY, now=0.0)

    assert turn.refusal is None
    assert conv.proposal is None
    assert turn.replies


def test_a_complete_address_is_proposed_after_the_pincode_check():
    conv = convo()
    turn = route_decision(
        conv,
        Decision(
            intent="address_update",
            line1="Flat 302, Shanti Apartments, Sector 21",
            landmark="SBI ATM",
            city="Bengaluru",
            pincode="560038",
        ),
        today=TODAY,
        now=0.0,
        pincode_result=OK_PINCODE,
    )

    assert turn.write is None
    assert conv.proposal.payload["landmark"] == "SBI ATM"


def test_an_address_without_a_house_number_is_refused():
    conv = convo()
    turn = route_decision(
        conv,
        Decision(
            intent="address_update",
            line1="Shanti Apartments",
            landmark="SBI ATM",
            city="Bengaluru",
            pincode="560038",
        ),
        today=TODAY,
        now=0.0,
        pincode_result=OK_PINCODE,
    )

    assert turn.refusal is Codes.ADDRESS_INCOMPLETE
    assert conv.proposal is None


def test_a_truncated_pincode_is_refused_rather_than_padded():
    conv = convo()
    turn = route_decision(
        conv,
        Decision(
            intent="address_update",
            line1="Flat 302, Shanti Apartments",
            landmark="SBI ATM",
            city="Bengaluru",
            pincode="40002",
        ),
        today=TODAY,
        now=0.0,
        pincode_result=PincodeResult("40002", valid=False, serviceable=False),
    )

    assert turn.refusal is Codes.PINCODE_INVALID
    assert conv.proposal is None


def test_an_unserviceable_pincode_is_its_own_refusal():
    conv = convo()
    turn = route_decision(
        conv,
        Decision(
            intent="address_update",
            line1="Flat 302, Shanti Apartments",
            landmark="SBI ATM",
            city="Bengaluru",
            pincode="000000",
        ),
        today=TODAY,
        now=0.0,
        pincode_result=PincodeResult("000000", valid=True, serviceable=False),
    )

    assert turn.refusal is Codes.PINCODE_UNSERVICEABLE


def test_prepaid_and_rto_both_wait_for_confirmation():
    for intent, outcome in (("prepaid", "prepaid"), ("rto", "rto")):
        conv = convo()
        turn = route_decision(conv, Decision(intent=intent), today=TODAY, now=0.0)
        assert turn.write is None
        assert conv.proposal.outcome == outcome


def test_abuse_closes_politely_with_no_write():
    # FR-3.11
    conv = convo()
    turn = route_decision(conv, Decision(intent="abuse"), today=TODAY, now=0.0)

    assert turn.write is None
    assert turn.needs_human is True
    assert conv.status == "needs_human"
    assert conv.proposal is None


def test_off_topic_steers_back_without_closing():
    # FR-3.12
    conv = convo()
    turn = route_decision(conv, Decision(intent="off_topic"), today=TODAY, now=0.0)

    assert turn.write is None
    assert conv.status == "open"
    assert turn.replies


def test_a_discount_request_is_declined_without_closing():
    # FR-3.13
    conv = convo()
    turn = route_decision(conv, Decision(intent="discount"), today=TODAY, now=0.0)

    assert turn.write is None
    assert conv.status == "open"


def test_stop_is_actioned_at_once_without_a_confirmation_turn():
    # FR-6.4 an opt-out must never wait behind a confirmation gate
    conv = convo()
    turn = route_decision(conv, Decision(intent="opt_out"), today=TODAY, now=0.0)

    assert turn.write == ("opt_out", {})
    assert conv.opted_out is True
    assert conv.status == "opted_out"


def test_an_opted_out_conversation_says_nothing_more():
    conv = convo()
    route_decision(conv, Decision(intent="opt_out"), today=TODAY, now=0.0)

    turn = route_decision(
        conv,
        Decision(intent="reattempt", day_offset=1, slot="morning"),
        today=TODAY,
        now=1.0,
    )

    assert turn.replies == []
    assert turn.write is None


def test_denying_a_proposal_clears_it():
    conv = convo()
    propose(conv, "reattempt", {"date": "2026-12-28", "slot": "morning"}, now=0.0)

    route_decision(conv, Decision(intent="deny"), today=TODAY, now=1.0)

    assert conv.proposal is None


def test_one_reminder_only():
    # FR-3.8
    conv = convo()
    assert reminder(conv) is not None
    assert reminder(conv) is None


def test_no_reminder_for_an_opted_out_or_handed_off_thread():
    opted_out = convo()
    opted_out.opted_out = True
    assert reminder(opted_out) is None

    handed_off = convo()
    handed_off.status = "needs_human"
    assert reminder(handed_off) is None


def test_the_reminder_speaks_the_conversations_language():
    conv = convo()
    conv.language = "ta"
    assert "நினைவூட்டல்" in reminder(conv)


@pytest.mark.parametrize(
    ("raw", "intent"),
    [
        ('{"intent": "affirm", "reply": "Yes, correct"}', "affirm"),
        ('{"intent": "REATTEMPT", "day_offset": 2, "slot": "morning"}', "reattempt"),
        ('{"intent": "something-invented"}', "unknown"),
        ("not json at all", "unknown"),
        ("[]", "unknown"),
    ],
)
def test_parse_decision_survives_a_bad_model_answer(raw, intent):
    assert parse_decision(raw).intent == intent


def test_parse_decision_keeps_the_extracted_fields():
    decision = parse_decision(
        '{"intent": "address_update", "line1": "Flat 302", "landmark": "SBI ATM",'
        ' "city": "Bengaluru", "pincode": "560038", "reply": "Theek hai?"}'
    )

    assert decision.line1 == "Flat 302"
    assert decision.landmark == "SBI ATM"
    assert decision.pincode == "560038"
    assert decision.reply == "Theek hai?"


def test_parse_decision_reads_json_out_of_a_code_fence():
    # Gemini's compatibility layer does not always honour response_format
    raw = '```json\n{"intent": "reattempt", "day_offset": 2, "slot": "morning"}\n```'
    decision = parse_decision(raw)

    assert decision.intent == "reattempt"
    assert decision.day_offset == 2


def test_parse_decision_reads_json_wrapped_in_prose():
    raw = 'Here is the decision: {"intent": "affirm", "reply": "Yes"} thanks'
    assert parse_decision(raw).intent == "affirm"


def test_parse_decision_coerces_a_string_day_offset():
    decision = parse_decision('{"intent": "reattempt", "day_offset": "2", "slot": "morning"}')
    assert decision.day_offset == 2


def test_parse_decision_normalises_a_hyphenated_or_spaced_intent():
    assert parse_decision('{"intent": "off-topic"}').intent == "off_topic"
    assert parse_decision('{"intent": "address update"}').intent == "address_update"


def test_parse_decision_accepts_a_descriptive_slot():
    assert parse_decision('{"intent": "reattempt", "slot": "Morning slot"}').slot == "morning"


def test_parse_decision_strips_punctuation_from_a_pincode():
    decision = parse_decision('{"intent": "address_update", "pincode": "560038."}')
    assert decision.pincode == "560038"


def test_parse_decision_does_not_pad_a_truncated_pincode():
    # the pilot pack plants five digit pincodes; they must survive as five
    decision = parse_decision('{"intent": "address_update", "pincode": "40002"}')
    assert decision.pincode == "40002"


def test_a_corrected_pincode_completes_the_address_from_the_previous_turn():
    # the pilot pack's truncated-pincode shape: address first, corrected
    # pincode three turns later
    conv = convo()
    truncated = PincodeResult("41102", valid=False, serviceable=False)

    first = route_decision(
        conv,
        Decision(
            intent="address_update",
            line1="Flat 302, Shanti Apartments, Sector 21",
            landmark="SBI ATM",
            city="Bengaluru",
            pincode="41102",
        ),
        today=TODAY,
        now=0.0,
        pincode_result=truncated,
    )
    assert first.refusal is Codes.PINCODE_INVALID
    assert conv.proposal is None

    second = route_decision(
        conv,
        Decision(intent="address_update", pincode="411021"),
        today=TODAY,
        now=1.0,
        pincode_result=PincodeResult("411021", valid=True, serviceable=True),
    )

    assert second.refusal is None
    assert conv.proposal is not None
    assert conv.proposal.payload["pincode"] == "411021"
    assert conv.proposal.payload["line1"] == "Flat 302, Shanti Apartments, Sector 21"
    assert conv.proposal.payload["landmark"] == "SBI ATM"

    third = route_decision(conv, Decision(intent="affirm"), today=TODAY, now=2.0)
    assert third.write == (
        "address_update",
        {
            "line1": "Flat 302, Shanti Apartments, Sector 21",
            "landmark": "SBI ATM",
            "city": "Bengaluru",
            "pincode": "411021",
        },
    )


def test_the_day_and_the_slot_can_arrive_in_two_messages():
    conv = convo()

    first = route_decision(conv, Decision(intent="reattempt", day_offset=2), today=TODAY, now=0.0)
    assert first.write is None
    assert conv.proposal is None, "no slot yet"

    second = route_decision(
        conv, Decision(intent="reattempt", slot="morning"), today=TODAY, now=1.0
    )

    assert second.refusal is None
    assert conv.proposal.payload == {"date": "2026-12-28", "slot": "morning"}


def test_the_draft_is_cleared_once_a_proposal_is_made():
    conv = convo()
    route_decision(
        conv,
        Decision(intent="reattempt", day_offset=2, slot="morning"),
        today=TODAY,
        now=0.0,
    )
    assert conv.draft == {}


@pytest.mark.parametrize(
    ("raw", "want"),
    [
        ("near SBI ATM", "SBI ATM"),
        ("Reliance Fresh ke paas", "Reliance Fresh"),
        ("SBI ATM ke pass", "SBI ATM"),
        ("Government school அருகில்", "Government school"),
        ("Hanuman temple", "Hanuman temple"),
    ],
)
def test_the_landmark_drops_the_relational_words(raw, want):
    decision = parse_decision('{"intent": "address_update", "landmark": "' + raw + '"}')
    assert decision.landmark == want


@pytest.mark.parametrize(
    ("raw_line1", "want"),
    [
        (
            "Flat 302, Shanti Apartments, Sector 21, near SBI ATM",
            "Flat 302, Shanti Apartments, Sector 21",
        ),
        ("12 MG Road, SBI ATM ke paas", "12 MG Road"),
        ("12 MG Road, Pune", "12 MG Road, Pune"),
        ("near SBI ATM", "near SBI ATM"),
    ],
)
def test_the_landmark_clause_is_not_repeated_inside_the_street_line(raw_line1, want):
    decision = parse_decision(
        '{"intent": "address_update", "landmark": "SBI ATM", "line1": "' + raw_line1 + '"}'
    )
    assert decision.line1 == want
