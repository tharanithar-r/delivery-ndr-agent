"""Read an address out of the customer's own message, locally.

FR-6.1 the address never goes to a model. The customer still has to be able to
correct it, so the fields are read here, in code, and only placeholders are
shown to the model. Everything this finds stays in this process.
"""

from __future__ import annotations

import re
from typing import Any

SPLIT_RE = re.compile(r",|\.\s|।|\n|;")

# markers that come before the landmark: "near SBI ATM"
LANDMARK_PREFIXES = (
    "near",
    "landmark",
    "opposite",
    "behind",
    "beside",
    "next to",
    "close to",
)

# markers that come after it: "Reliance Fresh ke paas"
LANDMARK_SUFFIXES = (
    "ke paas",
    "ke pass",
    "ke samne",
    "ke saamne",
    "ke aage",
    "के पास",
    "அருகில்",
)

PINCODE_LABELS = ("pincode", "pin code", "pincode:", "pin", "पिनकोड", "பின்கோட்", "பின்கோடு")

# A segment that only announces the correction - "the address is wrong",
# "address galat hai", "ghar ka number missing tha" - is not part of the street.
PREAMBLE_WORDS = (
    "address",
    "pata",
    "ghar ka number",
    "missing",
    "wrong",
    "galat",
    "change",
    "update",
    "correct",
    "thik",
    "sahi",
    "मुखवरा",
    "पता",
    "गलत",
    "முகவரி",
    "தவறு",
)

STREET_WORDS = (
    "flat",
    "house",
    "plot",
    "door",
    "building",
    "apartment",
    "apartments",
    "sector",
    "nagar",
    "colony",
    "street",
    "road",
    "cross",
    "lane",
    "block",
    "floor",
    "marg",
    "extension",
)

PINCODE_RE = re.compile(r"\b(\d{5,6})\b")

CITY_LABEL_RE = re.compile(r"^(?:city|town)\s*[:\-]?\s*(.+)$", re.IGNORECASE)
CITY_NAMES = frozenset(
    {
        "bengaluru",
        "bangalore",
        "mumbai",
        "delhi",
        "new delhi",
        "pune",
        "chennai",
        "kolkata",
        "hyderabad",
        "ahmedabad",
        "jaipur",
        "lucknow",
        "kanpur",
        "nagpur",
        "indore",
        "bhopal",
        "patna",
        "vadodara",
        "ludhiana",
        "agra",
        "nashik",
        "faridabad",
        "meerut",
        "rajkot",
        "varanasi",
        "aurangabad",
        "amritsar",
        "prayagraj",
        "ranchi",
        "coimbatore",
        "jabalpur",
        "gwalior",
        "vijayawada",
        "jodhpur",
        "madurai",
        "raipur",
        "kota",
        "guwahati",
        "chandigarh",
        "mysuru",
        "mysore",
        "tiruchirappalli",
        "bareilly",
        "aligarh",
        "tiruppur",
        "moradabad",
        "jalandhar",
        "bhubaneswar",
        "salem",
        "warangal",
        "guntur",
        "saharanpur",
        "gorakhpur",
        "bikaner",
        "noida",
        "jamshedpur",
        "cuttack",
        "kochi",
        "bhavnagar",
        "dehradun",
        "durgapur",
        "asansol",
        "rourkela",
        "kolhapur",
        "ajmer",
        "jamnagar",
        "ujjain",
        "siliguri",
        "jhansi",
        "jammu",
        "mangaluru",
        "mangalore",
        "erode",
        "belagavi",
        "tirunelveli",
        "gaya",
        "thiruvananthapuram",
        "udaipur",
        "kakinada",
        "kozhikode",
        "kurnool",
        "patiala",
        "agartala",
        "bhagalpur",
        "muzaffarnagar",
        "latur",
        "dhule",
        "rohtak",
        "bhilwara",
        "muzaffarpur",
        "ahmednagar",
        "mathura",
        "kollam",
        "kadapa",
        "bilaspur",
        "satara",
        "shimoga",
        "junagadh",
        "thrissur",
        "alwar",
        "nizamabad",
        "tumakuru",
        "khammam",
        "panipat",
        "darbhanga",
        "dewas",
        "karnal",
        "bathinda",
        "eluru",
        "purnia",
        "satna",
        "sonipat",
        "gurugram",
        "gurgaon",
        "ghaziabad",
        "navi mumbai",
        "thane",
    }
)

# "பின்கோடு 800" - a pincode the customer cut short. The label says it is the
# pincode whatever the digit count, so the digits are read (and then refused
# as invalid) instead of being left inside the street line.
LABELLED_PINCODE_RE = re.compile(
    r"(?:pincode|pin\s*code|pin|पिनकोड|பின்கோடு|பின்கோடு)\D{0,3}(\d{1,6})", re.IGNORECASE
)

# A segment made only of these is chat, not a street line ("Sorry", "Yes, correct").
FILLER_WORDS = frozenset(
    {
        "sorry",
        "no",
        "not",
        "है",
        "हूँ",
        "हूं",
        "actually",
        "wait",
        "माफ़",
        "माफ",
        "माफ़ी",
        "माफी",
        "कीजिए",
        "क्षमा",
        "करें",
        "कृपया",
        "मन्निक्कवुम",
        "மன்னிக்கவும்",
        "மன்னிக்க",
        "க்ஷமிக்கவும்",
        "தயவுசெய்து",
        "ok",
        "okay",
        "thanks",
        "thank",
        "you",
        "please",
        "pls",
        "ji",
        "sir",
        "madam",
        "ma'am",
        "yes",
        "yeah",
        "correct",
        "right",
        "fine",
        "haan",
        "han",
        "ha",
        "sahi",
        "theek",
        "thik",
        "aama",
        "seri",
        "sari",
        "hain",
        "hai",
        "ஆம்",
        "சரி",
        "हाँ",
        "हां",
        "ठीक",
        "सही",
    }
)


HOUSE_RE = re.compile(r"^[a-z]{0,3}[-/ ]?\d", re.IGNORECASE)


def _looks_like_street(segment: str) -> bool:
    """A street line starts with a house number or a street word - not "20%"."""
    words = segment.lower().split()
    if any(word.strip(",.") in STREET_WORDS for word in words[:2]):
        return True
    return bool(HOUSE_RE.match(segment.strip()))


def _is_filler(segment: str) -> bool:
    words = [w for w in re.split(r"[\s,]+", segment.lower()) if w]
    return bool(words) and all(word.strip(".,!") in FILLER_WORDS for word in words)


def _has_digit(segment: str) -> bool:
    return any(char.isdigit() for char in segment)


def _looks_like_preamble(segment: str) -> bool:
    """A segment with no digits that only talks about the correction itself."""
    lowered = segment.lower()
    if _has_digit(segment):
        return False
    return any(word in lowered for word in PREAMBLE_WORDS)


LEAD_WORDS = (
    "yes",
    "yeah",
    "yep",
    "ok",
    "okay",
    "sure",
    "haan",
    "han",
    "actually",
    "please",
    "pls",
    "use",
    "send it to",
    "send to",
    "deliver to",
    "deliver it to",
    "it is",
    "it's",
    "that is",
    "this is",
    "is",
    "it",
)


def _strip_lead(segment: str) -> str:
    text = segment.strip()
    # "yes, actually use 45 New Road" is a street line with a preamble in front
    changed = True
    while changed:
        changed = False
        for word in LEAD_WORDS:
            stripped = re.sub(rf"^{re.escape(word)}\b[\s,:-]*", "", text, flags=re.IGNORECASE)
            if stripped != text and stripped:
                text = stripped.lstrip()
                changed = True
    # "Full address: B-17" is a label, not part of the street
    text = re.sub(
        r"^(?:full |new |corrected |complete )?address\s*:?\s*",
        "",
        text,
        flags=re.IGNORECASE,
    )
    return text.strip()


NEGATIONS = ("no,", "no ", "not ", "actually ", "sorry,", "sorry ")


def _city_in(text: str, any_window: bool = False) -> str:
    """A city name in this text, ignoring a negated one after it.

    "Bengaluru not Hyderabad" is a correction: the first city is the answer.
    """
    lowered = text.strip(" ,.-").lower()
    if " not " in lowered:
        lowered = lowered.split(" not ", 1)[0]
    for prefix in NEGATIONS:
        while lowered.startswith(prefix.strip()):
            cut = len(prefix) if prefix.endswith(" ") else 1
            lowered = lowered[cut:].strip()

    # "Bengaluru 560038" - the pincode may share the segment with the city
    stripped = re.sub(r"\d+", " ", lowered).strip()
    for candidate in (lowered, stripped):
        words = [w for w in re.split(r"\s+", candidate.strip(" ,.-")) if w]
        if any_window:
            for size in (2, 1):
                for start in range(0, max(0, len(words) - size + 1)):
                    window = " ".join(words[start : start + size])
                    if window in CITY_NAMES:
                        return window.title()
        elif words and " ".join(words) in CITY_NAMES:
            # "Delhi Road" is a street; "Bengaluru" is a city
            return " ".join(words).title()
    return ""


HOUSE_FIX_RE = re.compile(
    r"(?:house|flat|plot|door)\s*(?:no\.?|number|num|#)?\s*(?:to|is|=|:)?\s*(\d+[a-zA-Z]?)\b",
    re.IGNORECASE,
)


def parse_address(text: str) -> dict[str, Any]:
    """Pull line1, landmark and pincode out of one message.

    Returns only what it found: an empty dict means this message carries no
    address, and the caller keeps using whatever the conversation already has.
    """
    if not text:
        return {}

    found: dict[str, Any] = {}

    pincode_match = list(PINCODE_RE.finditer(text)) or list(LABELLED_PINCODE_RE.finditer(text))
    if pincode_match:
        found["pincode"] = pincode_match[-1].group(1)

    street: list[str] = []
    for raw in SPLIT_RE.split(text):
        segment = raw.strip(" \t,.;")
        if not segment:
            continue

        lowered = segment.lower()

        # The segment that carries the pincode is not a street line - but it
        # can also hold the landmark or the city ("near Test Park Bengaluru
        # 560038"), so take the digits out and read the rest.
        if found.get("pincode") and found["pincode"] in segment:
            labelled_pincode = any(label in lowered for label in PINCODE_LABELS)
            segment = segment.replace(found["pincode"], "").strip(" ,.-")
            if not segment or labelled_pincode:
                # "pincode 560038" / "பின்கோடு 560038": the digits were the segment
                continue
            lowered = segment.lower()

        prefix = next((m for m in LANDMARK_PREFIXES if lowered.startswith(m)), None)
        suffix = next((m for m in LANDMARK_SUFFIXES if lowered.endswith(m)), None)
        if prefix:
            landmark = segment[len(prefix) :].strip(" :-")
        elif suffix:
            landmark = segment[: -len(suffix)].strip(" :-,")
        else:
            landmark = None

        if landmark is not None:
            spoken = _city_in(landmark, any_window=True)
            if spoken and spoken.lower() != landmark.strip().lower():
                # "near Test Park Bengaluru" - the city is not part of the landmark
                head = re.split(rf"\b{re.escape(spoken)}\b", landmark, flags=re.IGNORECASE)[0]
                landmark = head.strip(" ,-")
                if "city" not in found:
                    found["city"] = spoken
            if landmark and "landmark" not in found:
                found["landmark"] = landmark
            continue

        labelled = CITY_LABEL_RE.match(segment)
        if labelled:
            city = labelled.group(1).strip(" ,.-")
            if city and "city" not in found:
                found["city"] = city
            continue

        city = _city_in(segment)
        if city:
            if "city" not in found:
                found["city"] = city
            continue

        if _looks_like_preamble(segment) or _is_filler(segment):
            continue

        street.append(_strip_lead(segment))

    # Only claim an address when something in the message says so: a pincode,
    # a landmark, or a segment with a house number or a street word. Without
    # this, "Main ghar pe nahi tha" reads as a street line and the model is
    # handed a placeholder instead of the customer's actual message.
    fix = HOUSE_FIX_RE.search(text)
    strong = bool(found.get("pincode")) or "landmark" in found or "city" in found or fix is not None
    if not strong:
        strong = any(_looks_like_street(segment) for segment in street)
    if not strong:
        return {}

    if fix and not ({"pincode", "landmark", "city"} & set(found)):
        # "wait change house number to 15" - a correction to an address we
        # already hold, not a street line
        found["house_number"] = fix.group(1)
    elif street:
        found["line1"] = ", ".join(part for part in street if part)

    return found


# --- de-identification for anything that is not the address flow -----------

# "My name is Synthetic Person" and its Hindi equivalents.
NAME_PATTERNS = (
    re.compile(
        r"\b(?:my name is|i am|i'm|this is)\s+"
        r"([^\W\d_][\w\u0900-\u097f\u0b80-\u0bff]*(?:\s+[^\W\d_][\w\u0900-\u097f\u0b80-\u0bff]*){0,3})",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:mera naam|naam)\s+"
        r"([^\W\d_][\w\u0900-\u097f\u0b80-\u0bff]*(?:\s+[^\W\d_][\w\u0900-\u097f\u0b80-\u0bff]*){0,3})\s+(?:hai|है)",
        re.IGNORECASE,
    ),
    # "Customer: priya sharma" - a labelled name, lower case or not
    re.compile(
        r"\b(?:customer|name|naam|grahak|naam)\s*(?:name)?\s*[:\-\u2013]\s*"
        r"([^\W\d_][\w\u0900-\u097f\u0b80-\u0bff]*(?:\s+[^\W\d_][\w\u0900-\u097f\u0b80-\u0bff]*){0,3})",
        re.IGNORECASE,
    ),
)

# A segment is treated as a street line for redaction when it opens with a
# house number and carries at least two words ("12 Example Street"), or names
# a street at all - "48 characters" is neither.
STREET_NUMBER_RE = re.compile(r"^[a-z]{0,3}[-/ ]?\d+", re.IGNORECASE)


# "Synthetic Person" on its own - two or more capitalised words in a row.
PROPER_NOUN_RE = re.compile(r"\b[A-Z][a-z]{2,}(?:\s+[A-Z][a-z]{2,})+\b")


def redact_names(text: str) -> str:
    """FR-6.1 a customer's name never reaches a model or a log line."""
    if not text:
        return text
    out = text
    for index, pattern in enumerate(NAME_PATTERNS, start=1):
        out = pattern.sub(f"__NAME{index}__", out)
    return PROPER_NOUN_RE.sub("__NAME1__", out)


def _street_for_redaction(segment: str) -> bool:
    lowered = segment.lower()
    if any(word in lowered.split() for word in STREET_WORDS):
        return True
    if not STREET_NUMBER_RE.match(segment.strip()):
        return False
    words = [w for w in re.split(r"\s+", segment.strip()) if w]
    return len(words) >= 3


def redact_streets(text: str) -> str:
    """FR-6.1 replace street lines in free text - remarks, logs - with a token."""
    if not text:
        return text
    parts = SPLIT_RE.split(text)
    if len(parts) == 1 and not _street_for_redaction(parts[0]):
        return text
    out: list[str] = []
    for part in parts:
        segment = part.strip()
        if segment and _street_for_redaction(segment):
            out.append("__ADDR1__")
        else:
            out.append(part)
    separator = ", " if "," in text else " "
    return separator.join(part.strip() for part in out).strip()
