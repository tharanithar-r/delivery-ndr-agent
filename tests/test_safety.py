from app.safety import mask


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
