"""PII masking.

FR-6.2 no customer name, phone number or address in a log, a timeline
detail, an error report or a metric label.

The regexes catch the two shapes that can be recognised on sight, a ten
digit phone number and a six digit pincode. Names and street addresses
have no reliable shape, so callers pass them in `extra` when they must
appear in free text at all - better still, do not pass them.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

PHONE_RE = re.compile(r"\b\d{10}\b")
PINCODE_RE = re.compile(r"\b\d{6}\b")


def mask(text: str, extra: Iterable[str] = ()) -> str:
    """Redact phone numbers, pincodes and any literal values given in `extra`."""
    if not text:
        return text

    for value in sorted((v for v in extra if v), key=len, reverse=True):
        text = re.sub(re.escape(value), "[redacted]", text, flags=re.IGNORECASE)

    text = PHONE_RE.sub("[redacted-phone]", text)
    return PINCODE_RE.sub("[redacted-pincode]", text)
