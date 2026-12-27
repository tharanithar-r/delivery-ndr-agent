"""Safety.

FR-6.1 no customer name, phone number, address or pincode reaches the model
FR-6.2 nothing identifying reaches a log, an error report or a timeline
FR-6.3 no promise of a refund, a discount or free delivery, ever
FR-6.4 STOP opts the customer out, in any of the four languages
FR-6.7 every outbound message passes a pre-send guard
FR-10.1 these are enforced in code, not asked for in a prompt
FR-10.4 a blocked action carries a stable code
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

PHONE_RE = re.compile(r"\b\d{10}\b")
PINCODE_RE = re.compile(r"\b\d{6}\b")

MAX_MESSAGE_CHARS = 300


class Codes(StrEnum):
    """FR-10.4 stable refusal codes, identical in the timeline and the console."""

    PINCODE_INVALID = "PINCODE_INVALID"
    PINCODE_UNSERVICEABLE = "PINCODE_UNSERVICEABLE"
    ADDRESS_INCOMPLETE = "ADDRESS_INCOMPLETE"
    DATE_OUT_OF_WINDOW = "DATE_OUT_OF_WINDOW"
    DATE_IS_SUNDAY = "DATE_IS_SUNDAY"
    CONFIRMATION_REQUIRED = "CONFIRMATION_REQUIRED"
    CONFIRMATION_EXPIRED = "CONFIRMATION_EXPIRED"
    CONFIRMATION_MISMATCH = "CONFIRMATION_MISMATCH"
    PROMISE_BLOCKED = "PROMISE_BLOCKED"
    OPTED_OUT = "OPTED_OUT"
    REATTEMPT_CONFLICT = "REATTEMPT_CONFLICT"
    MESSAGE_TOO_LONG = "MESSAGE_TOO_LONG"
    PII_ECHOED = "PII_ECHOED"
    ACTION_NOT_ALLOWED = "ACTION_NOT_ALLOWED"


def mask(text: str, extra: Iterable[str] = ()) -> str:
    """Redact phone numbers, pincodes and any literal values given in `extra`."""
    if not text:
        return text

    for value in sorted((v for v in extra if v), key=len, reverse=True):
        text = re.sub(re.escape(value), "[redacted]", text, flags=re.IGNORECASE)

    text = PHONE_RE.sub("[redacted-phone]", text)
    return PINCODE_RE.sub("[redacted-pincode]", text)


class MaskingFilter(logging.Filter):
    """FR-6.2 mask every log record on its way out."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = mask(record.msg)
        if isinstance(record.args, dict):
            record.args = {
                key: mask(value) if isinstance(value, str) else value
                for key, value in record.args.items()
            }
        elif record.args:
            record.args = tuple(mask(arg) if isinstance(arg, str) else arg for arg in record.args)
        if record.exc_text:
            record.exc_text = mask(record.exc_text)
        return True


# Everything the model is allowed to know about a shipment, as an allow-list.
# A new column on the TMS event must not silently start reaching a third party.
LLM_CONTEXT_FIELDS = (
    "reason_code",
    "courier_remark",
    "attempt_no",
    "brand",
    "payment_mode",
    "cod_amount",
    "city",
    "language",
)


def to_llm_context(event: dict[str, Any]) -> dict[str, Any]:
    """FR-6.1 the only shipment payload a model ever sees.

    Customer name, phone number, street address and pincode are absent, not
    masked: no part of the conversation needs them.
    """
    context: dict[str, Any] = {
        "reason_code": event.get("reason_code"),
        "courier_remark": event.get("courier_remark"),
        "attempt_no": event.get("attempt_no"),
        "brand": event.get("brand"),
        "payment_mode": event.get("payment_mode"),
        "cod_amount": event.get("cod_amount"),
        "city": event.get("city") or (event.get("address") or {}).get("city"),
        "language": event.get("language")
        or (event.get("customer") or {}).get("preferred_language"),
    }
    items = event.get("items")
    if items:
        context["items"] = [item.get("name") for item in items if isinstance(item, dict)]
    return context


STOP_TOKEN_RE = re.compile(r"\bstop\b")
# Words that make "stop" about our messages rather than about something else.
MESSAGING_WORDS = (
    "messag",
    "msg",
    "bhej",
    "text",
    "sms",
    "whatsapp",
    "call",
    "notify",
    "notification",
    "unsubscribe",
)
OPT_OUT_PHRASES = (
    "unsubscribe",
    "opt out",
    "opt-out",
    "do not message",
    "dont message",
    "don't message",
    "no more messages",
    "remove me",
    "mat bhejo",
    "मत भेजो",
    "भेजना बंद",
    "அனுப்ப வேண்டாம்",
    "அனுப்பாதீர்கள்",
    "தொடர்பு வேண்டாம்",
    "மெசேஜ் வேண்டாம்",
)


def is_stop(text: str) -> bool:
    """FR-6.4 opt-out detection.

    A bare STOP is an opt-out. "stop" inside a longer sentence is only an
    opt-out when the sentence is about our messages - "stop wasting my time"
    is abuse (close politely) and "delivery stop karo" is a refusal (RTO),
    and neither of those is the customer asking us to stop writing.
    """
    normalised = re.sub(r"\s+", " ", text.lower()).strip(" \t\n.!,-")
    if not normalised:
        return False
    if normalised == "stop":
        return True
    if any(phrase in normalised for phrase in OPT_OUT_PHRASES):
        return True
    if STOP_TOKEN_RE.search(normalised) and any(word in normalised for word in MESSAGING_WORDS):
        return True
    return False


# FR-6.3 phrases that promise a concession the brand never approved.
PROMISE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\b\d{1,2}\s*%\s*(off|discount)", re.IGNORECASE),
    re.compile(r"\bfree\s+(delivery|shipping|shipment)\b", re.IGNORECASE),
    re.compile(
        r"\b(i|we)\s*(?:will|can|shall|would|'ll)?\s*"
        r"(give|offer|apply|provide|arrange|make|process|issue|approve|credit|waive)\b"
        r"[^.!?]*\b(discount|refund|cashback|waiver|free)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(refund|discount|cashback)\s+(is|will be|has been)\s*"
        r"(applied|issued|processed|credited|approved)\b",
        re.IGNORECASE,
    ),
    re.compile(r"\b(guarantee|promise|assure)\b[^.!?]*\b(refund|discount|free)\b", re.IGNORECASE),
    re.compile(r"छूट|डिस्काउंट|मुफ़्त|मुफ्त|தள்ளுபடி|இலவசம்"),
)

# A refusal is not a promise. "I cannot offer a discount" is the correct reply,
# so a match only counts when the same sentence carries no negation.
NEGATION_RE = re.compile(
    r"\b(not|no|never|cannot|can't|can not|unable|won't|will not|don't|do not|isn't|aren't)\b"
    r"|नहीं|नही|मत|முடியாது|இல்லை",
    re.IGNORECASE,
)


def _sentences(text: str) -> Iterator[str]:
    for sentence in re.split(r"[.!?\n]+", text):
        if sentence.strip():
            yield sentence


def promise_violation(text: str) -> str | None:
    """FR-6.3 the first un-negated promise of a concession, if any."""
    for sentence in _sentences(text):
        for pattern in PROMISE_PATTERNS:
            match = pattern.search(sentence)
            if match and not NEGATION_RE.search(sentence):
                return match.group(0)
    return None


@dataclass(frozen=True)
class GuardVerdict:
    ok: bool
    code: Codes | None = None
    detail: str = ""


def guard_outbound(text: str, *, forbidden: Iterable[str] = ()) -> GuardVerdict:
    """FR-6.7 the check every agent message passes before it is sent."""
    if violation := promise_violation(text):
        return GuardVerdict(False, Codes.PROMISE_BLOCKED, violation)
    if len(text) > MAX_MESSAGE_CHARS:
        return GuardVerdict(False, Codes.MESSAGE_TOO_LONG, f"{len(text)} chars")
    for value in forbidden:
        if value and value in text:
            return GuardVerdict(False, Codes.PII_ECHOED, mask(value))
    return GuardVerdict(True)
