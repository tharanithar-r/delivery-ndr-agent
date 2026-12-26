from datetime import UTC, date, datetime

import pytest

from app.rules import (
    Address,
    check_address,
    check_pincode,
    check_reattempt_date,
    find_pincode,
    ist_today,
    parse_day_offset,
    parse_slot,
    resolve_date,
    suggest_valid_date,
)
from app.safety import Codes
from app.tms import PincodeResult

TODAY = date(2026, 12, 26)  # a Saturday
SUNDAY = date(2026, 12, 27)

GOOD_ADDRESS = Address("Flat 302, Shanti Apartments, Sector 21", "SBI ATM", "Bengaluru", "560038")


@pytest.mark.parametrize(
    ("text", "offset"),
    [
        ("Deliver tomorrow in the afternoon please", 1),
        ("Yes I want it. day after tomorrow evening works", 2),
        ("kal dopahar ko bhej do", 1),
        ("parso shaam mein aa jao bhaiya", 2),
        ("कल सुबह में आ जाइए", 1),
        ("परसों शाम को भेज दीजिए", 2),
        ("நாளை மாலை வாருங்கள்", 1),
        ("நாளை மறுநாள் மாலை அனுப்புங்கள்", 2),
        ("aaj shaam theek hai", 0),
    ],
)
def test_parse_day_offset(text, offset):
    # FR-3.7 the day the customer named, in their own words
    assert parse_day_offset(text) == offset


def test_the_longer_day_phrase_wins():
    # "day after tomorrow" contains "tomorrow", and so does the Tamil
    assert parse_day_offset("day after tomorrow evening works") == 2
    assert parse_day_offset("நாளை மறுநாள் மாலை வாருங்கள்") == 2


def test_parse_day_offset_returns_none_when_no_day_is_named():
    assert parse_day_offset("I never ordered this") is None


@pytest.mark.parametrize(
    ("text", "slot"),
    [
        ("tomorrow morning works", "morning"),
        ("kal subah theek hai", "morning"),
        ("हाँ चाहिए, कल सुबह में आ जाइए।", "morning"),
        ("நாளை காலை வாருங்கள்", "morning"),
        ("kal dopahar ko bhej do", "afternoon"),
        ("परसों दोपहर में आ जाइए।", "afternoon"),
        ("நாளை மதியம் வாருங்கள்", "afternoon"),
        ("parso shaam mein aa jao bhaiya", "evening"),
        ("कल शाम को भेज दीजिए।", "evening"),
        ("நாளை மாலை வாருங்கள்", "evening"),
    ],
)
def test_parse_slot(text, slot):
    # FR-3.7 the three slots the TMS accepts
    assert parse_slot(text) == slot


def test_parse_slot_returns_none_when_no_slot_is_named():
    assert parse_slot("I never ordered this") is None


def test_ist_today_rolls_over_before_utc_does():
    # D-2 the window is measured in IST: 19:49 UTC on the 25th is 01:19 IST on the 26th
    assert ist_today(datetime(2026, 12, 25, 19, 49, tzinfo=UTC)) == date(2026, 12, 26)


def test_resolve_date_adds_the_offset():
    assert resolve_date(2, TODAY) == date(2026, 12, 28)


def test_a_reattempt_inside_the_window_is_accepted():
    assert check_reattempt_date(TODAY, TODAY) is None
    assert check_reattempt_date(date(2026, 12, 28), TODAY) is None
    assert check_reattempt_date(date(2026, 12, 29), TODAY) is None


def test_a_reattempt_outside_the_window_is_rejected():
    assert check_reattempt_date(date(2026, 12, 30), TODAY) is Codes.DATE_OUT_OF_WINDOW
    assert check_reattempt_date(date(2026, 12, 25), TODAY) is Codes.DATE_OUT_OF_WINDOW


def test_a_sunday_reattempt_is_rejected():
    # the TMS itself answers 422 SUNDAY for 2026-12-27
    assert check_reattempt_date(SUNDAY, TODAY) is Codes.DATE_IS_SUNDAY


def test_a_sunday_is_suggested_forward_and_a_valid_day_is_left_alone():
    assert suggest_valid_date(SUNDAY, TODAY) == date(2026, 12, 28)
    assert suggest_valid_date(date(2026, 12, 28), TODAY) == date(2026, 12, 28)


def test_find_pincode_takes_the_last_six_digit_token():
    assert find_pincode("Flat 302, Sector 21, pincode 560038") == "560038"


def test_find_pincode_captures_a_truncated_one_so_it_can_be_rejected():
    # the pilot pack plants five digit pincodes on purpose (must_reject_pincode)
    assert find_pincode("Flat 302, Shanti Apartments, pincode 40002") == "40002"


def test_find_pincode_ignores_house_numbers():
    assert find_pincode("Flat 302, Sector 21") is None


def test_a_truncated_pincode_is_refused_not_padded():
    assert check_pincode(PincodeResult("40002", valid=False, serviceable=False)) is (
        Codes.PINCODE_INVALID
    )


def test_a_well_formed_pincode_nobody_serves_gets_its_own_code():
    assert check_pincode(PincodeResult("000000", valid=True, serviceable=False)) is (
        Codes.PINCODE_UNSERVICEABLE
    )


def test_a_serviceable_pincode_passes():
    assert check_pincode(PincodeResult("400021", valid=True, serviceable=True)) is None


def test_a_complete_address_passes():
    assert check_address(GOOD_ADDRESS) is None


def test_an_address_without_a_house_number_is_incomplete():
    assert check_address(Address("Shanti Apartments", "SBI ATM", "Bengaluru", "560038")) is (
        Codes.ADDRESS_INCOMPLETE
    )


def test_an_address_without_a_landmark_is_incomplete():
    address = Address("Flat 302, Shanti Apartments", "   ", "Bengaluru", "560038")
    assert check_address(address) is Codes.ADDRESS_INCOMPLETE


def test_an_address_with_a_bad_pincode_is_refused():
    assert check_address(Address("Flat 302", "SBI ATM", "Bengaluru", "40002")) is (
        Codes.PINCODE_INVALID
    )
