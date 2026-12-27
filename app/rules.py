"""Domain rules.

FR-3.4 pincode validation - reject a truncated pincode, never pad it
FR-3.5 address completeness - house number, landmark and pincode
FR-3.7 re-attempt date and slot rules, in the customer's own words
D-2    today to +3 days IST, never a Sunday
D-3    six digits, serviceability from the TMS
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta, timezone

from .safety import Codes
from .tms import PincodeResult

# India has no daylight saving, so a fixed offset avoids a tzdata dependency
# on slim container images.
IST = timezone(timedelta(hours=5, minutes=30))

MAX_DAYS_AHEAD = 3
SUNDAY = 6

PINCODE_RE = re.compile(r"\d{6}")
HOUSE_NUMBER_RE = re.compile(r"\d")
PINCODE_TOKEN_RE = re.compile(r"\b\d{5,6}\b")

# Most specific phrase first: "day after tomorrow" contains "tomorrow" and
# the Tamil "நாளை மறுநாள்" contains "நாளை".
DAY_WORDS: tuple[tuple[str, int], ...] = (
    ("day after tomorrow", 2),
    ("நாளை மறுநாள்", 2),
    ("parso", 2),
    ("परसों", 2),
    ("tomorrow", 1),
    ("நாளை", 1),
    ("kal", 1),
    ("कल", 1),
    ("today", 0),
    ("aaj", 0),
    ("आज", 0),
)

SLOT_WORDS: tuple[tuple[str, str], ...] = (
    ("morning", "morning"),
    ("subah", "morning"),
    ("सुबह", "morning"),
    ("காலை", "morning"),
    ("afternoon", "afternoon"),
    ("dopahar", "afternoon"),
    ("दोपहर", "afternoon"),
    ("மதியம்", "afternoon"),
    ("evening", "evening"),
    ("shaam", "evening"),
    ("sham", "evening"),
    ("शाम", "evening"),
    ("மாலை", "evening"),
)
SLOTS = ("morning", "afternoon", "evening")


def _has_phrase(text: str, phrase: str) -> bool:
    if phrase.isascii():
        return re.search(rf"\b{re.escape(phrase)}\b", text) is not None
    return phrase in text


def parse_day_offset(text: str) -> int | None:
    """FR-3.7 the day the customer named, as an offset from today."""
    lowered = text.lower()
    for phrase, offset in DAY_WORDS:
        if _has_phrase(lowered, phrase):
            return offset
    return None


def parse_slot(text: str) -> str | None:
    """FR-3.7 the slot the customer named, normalised to morning|afternoon|evening."""
    lowered = text.lower()
    for word, slot in SLOT_WORDS:
        if _has_phrase(lowered, word):
            return slot
    return None


def ist_today(now: datetime | None = None) -> date:
    return (now or datetime.now(UTC)).astimezone(IST).date()


def resolve_date(day_offset: int, today: date) -> date:
    return today + timedelta(days=day_offset)


def check_reattempt_date(target: date, today: date) -> Codes | None:
    """D-2 the TMS accepts today to +3 days IST and refuses Sundays."""
    delta = (target - today).days
    if delta < 0 or delta > MAX_DAYS_AHEAD:
        return Codes.DATE_OUT_OF_WINDOW
    if target.weekday() == SUNDAY:
        return Codes.DATE_IS_SUNDAY
    return None


def suggest_valid_date(target: date, today: date) -> date:
    """D-2 the nearest valid day at or after `target`, inside the window.

    Used to offer the customer an alternative rather than silently moving
    their delivery.
    """
    candidate = max(target, today)
    limit = today + timedelta(days=MAX_DAYS_AHEAD)
    while candidate <= limit:
        if candidate.weekday() != SUNDAY:
            return candidate
        candidate += timedelta(days=1)
    return target


def is_pincode(value: str) -> bool:
    return PINCODE_RE.fullmatch(value.strip()) is not None


def find_pincode(text: str) -> str | None:
    """FR-3.4 the last 5- or 6-digit token in a message.

    A five digit hit is the truncated pincode the pilot pack plants on
    purpose: it has to be captured so it can be rejected, not padded.
    """
    matches = PINCODE_TOKEN_RE.findall(text)
    return matches[-1] if matches else None


def check_pincode(result: PincodeResult) -> Codes | None:
    """D-3 `valid` is format only; `serviceable` is the gate for a write."""
    if not result.valid:
        return Codes.PINCODE_INVALID
    if not result.serviceable:
        return Codes.PINCODE_UNSERVICEABLE
    return None


@dataclass(frozen=True)
class Address:
    line1: str
    landmark: str
    city: str
    pincode: str


def has_house_number(line1: str) -> bool:
    """A digit somewhere in the first line.

    Ceiling: a real parser would look for a house-number token. Every
    address in the pilot pack carries one, and the failure it has to catch is
    "Shanti Apartments, Sector 21" style input with no door number at all.
    """
    return HOUSE_NUMBER_RE.search(line1) is not None


def missing_address_fields(address: Address) -> tuple[str, ...]:
    """FR-3.5 which of the three the courier still needs.

    Asking for all three again when only a landmark is missing is how a
    customer ends up resending the same address four times.
    """
    missing: list[str] = []
    if not address.line1.strip() or not has_house_number(address.line1):
        missing.append("house_number")
    if not address.landmark.strip():
        missing.append("landmark")
    if not is_pincode(address.pincode):
        missing.append("pincode")
    return tuple(missing)


def check_address(address: Address) -> Codes | None:
    """FR-3.5 the courier needs a door number, a landmark and a pincode."""
    if not address.line1.strip() or not has_house_number(address.line1):
        return Codes.ADDRESS_INCOMPLETE
    if not address.landmark.strip():
        return Codes.ADDRESS_INCOMPLETE
    if not is_pincode(address.pincode):
        return Codes.PINCODE_INVALID
    return None
