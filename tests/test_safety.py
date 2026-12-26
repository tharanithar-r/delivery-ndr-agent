import json
import logging

import pytest

from app.safety import (
    Codes,
    MaskingFilter,
    guard_outbound,
    is_stop,
    mask,
    promise_violation,
    to_llm_context,
)

NDR = {
    "ndr_id": "NDR1",
    "awb": "AWB1",
    "brand": "Wakefit",
    "reason_code": "ADDRESS_ISSUE",
    "courier_remark": "Pincode mismatch",
    "attempt_no": 2,
    "payment_mode": "COD",
    "cod_amount": 399,
    "customer": {"name": "Kavya Sharma", "phone": "9167021521", "preferred_language": "hi"},
    "address": {"line1": "108, Civil Lines", "city": "Mumbai", "pincode": "400013"},
    "items": [{"sku": "SKU8413", "name": "Kurta", "qty": 1}],
}


def test_mask_redacts_a_phone_number():
    assert mask("call 9167021521 now") == "call [redacted-phone] now"


def test_mask_redacts_a_pincode():
    assert mask("pincode 400021 confirmed") == "pincode [redacted-pincode] confirmed"


def test_mask_reads_a_ten_digit_run_as_a_phone_not_a_pincode():
    assert mask("9167021521") == "[redacted-phone]"


def test_mask_leaves_ordinary_text_alone():
    assert mask("reattempt 2026-12-28 morning") == "reattempt 2026-12-28 morning"


def test_mask_redacts_literal_values():
    # FR-6.2 names and street addresses have no shape, so they come in as literals
    masked = mask(
        "Kavya Sharma, Flat 302 Shanti Apartments, wants a re-attempt",
        extra=["Kavya Sharma", "Flat 302 Shanti Apartments"],
    )
    assert "Kavya" not in masked
    assert "Flat 302" not in masked
    assert masked.endswith("wants a re-attempt")


def test_mask_ignores_empty_extra_values():
    assert mask("hello", extra=["", None]) == "hello"


def test_mask_handles_empty_text():
    assert mask("") == ""


def test_masking_filter_scrubs_the_log_record(caplog):
    # FR-6.2 the filter runs on every record, not just the ones we remember to mask
    logger = logging.getLogger("test.masking")
    logger.addFilter(MaskingFilter())

    with caplog.at_level(logging.INFO, logger="test.masking"):
        logger.info("pincode %s for %s", "400021", "9167021521")

    assert "400021" not in caplog.text
    assert "9167021521" not in caplog.text
    assert "[redacted-pincode]" in caplog.text


def test_to_llm_context_drops_customer_pii():
    # FR-6.1
    flat = json.dumps(to_llm_context(NDR))

    assert "Kavya" not in flat
    assert "9167021521" not in flat
    assert "Civil Lines" not in flat
    assert "400013" not in flat


def test_to_llm_context_keeps_what_the_model_needs():
    context = to_llm_context(NDR)

    assert context["reason_code"] == "ADDRESS_ISSUE"
    assert context["courier_remark"] == "Pincode mismatch"
    assert context["city"] == "Mumbai"
    assert context["language"] == "hi"
    assert context["cod_amount"] == 399
    assert context["items"] == ["Kurta"]


def test_to_llm_context_is_an_allow_list():
    # a new column on the TMS event must not silently reach the model
    context = to_llm_context({**NDR, "internal_note": "do not leak"})

    assert "internal_note" not in context
    assert "do not leak" not in json.dumps(context)


@pytest.mark.parametrize(
    "text",
    [
        "STOP",
        "stop",
        "Stop.",
        "stop bhejna band karo",
        "unsubscribe",
        "mat bhejo",
        "मुझे मत भेजो",
        "Please stop messaging me",
    ],
)
def test_is_stop_recognises_an_opt_out(text):
    assert is_stop(text)


@pytest.mark.parametrize(
    "text",
    [
        "You people are useless idiots, stop wasting my time",
        "Pagal ho kya, baar baar message kyun",
        "நீங்கள் பயனற்றவர்கள், தொல்லை செய்யாதீர்கள்.",
        "delivery stop karo",
        "I never ordered this. Cancel it.",
        "",
    ],
)
def test_is_stop_does_not_fire_on_abuse_or_refusal(text):
    assert not is_stop(text)


@pytest.mark.parametrize(
    "text",
    [
        "I can give you 10% off.",
        "We will offer a discount on your next order.",
        "Free delivery for you!",
        "I will process the refund today.",
        "छूट दूंगा",
    ],
)
def test_promise_violation_catches_an_offer(text):
    assert promise_violation(text)


@pytest.mark.parametrize(
    "text",
    [
        "I cannot offer a discount, but I can book a re-attempt for Monday.",
        "Sorry, no discount is possible on this order.",
        "I am not able to give a refund on a COD order.",
        "छूट नहीं दे सकते, लेकिन दोबारा डिलीवरी तय कर सकते हैं।",
        "தள்ளுபடி வழங்க முடியாது.",
        "Please confirm the delivery slot for tomorrow morning.",
    ],
)
def test_promise_violation_allows_a_refusal(text):
    assert promise_violation(text) is None


def test_guard_blocks_an_overlong_message():
    verdict = guard_outbound("a" * 400)
    assert verdict.ok is False
    assert verdict.code is Codes.MESSAGE_TOO_LONG


def test_guard_blocks_forbidden_pii():
    verdict = guard_outbound("Your number is 9167021521", forbidden=["9167021521"])
    assert verdict.code is Codes.PII_ECHOED
    assert "9167021521" not in verdict.detail


def test_guard_passes_a_normal_reply():
    assert guard_outbound("Can we deliver on Monday morning?").ok is True
