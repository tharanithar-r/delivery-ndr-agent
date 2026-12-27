"""Conversation state machine.

FR-3.3  one structured outcome per conversation
FR-3.6  nothing is written until the customer affirms the proposal
FR-3.8  one reminder, then the ops desk
FR-3.11 abuse closes politely, with no write
FR-3.12 off-topic steers back to the parcel
FR-3.13 no refund, no discount, no free delivery
FR-10.1 the classification is the model's, the decision to write is code's
FR-10.3 a single-use confirmation token bound to the proposal
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import secrets
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from .replies import address_need, day_label, say, slot_word
from .rules import (
    SLOTS,
    Address,
    check_address,
    check_pincode,
    check_reattempt_date,
    missing_address_fields,
    resolve_date,
    suggest_valid_date,
)
from .safety import Codes
from .tms import PincodeResult

TOKEN_TTL = 600.0

OUTCOMES = ("reattempt", "address_update", "prepaid", "rto", "opt_out")
NO_WRITE_OUTCOMES = ("close_politely", "redirect", "no_promise")

INTENTS = (
    "reattempt",
    "address_update",
    "prepaid",
    "rto",
    "opt_out",
    "address_query",
    "abuse",
    "off_topic",
    "discount",
    "affirm",
    "deny",
    "unknown",
)

REMINDERS = {
    "en": "Just a reminder - your delivery is on hold. Reply here and we will sort it out.",
    "hi": "याद दिला रहे हैं - आपकी डिलीवरी रुकी हुई है। यहाँ जवाब दें, हम इसे ठीक कर देंगे।",
    "hinglish": "Bas ek reminder - aapki delivery ruki hui hai. Yahan reply karein, hum theek "
    "kar denge.",
    "ta": "நினைவூட்டல் - உங்கள் டெலிவரி நிலுவையில் உள்ளது. இங்கே பதிலளியுங்கள், சரி செய்கிறோம்.",
}

# Fallbacks, used only when the model returned no wording of its own.
ASK_WHEN = "Which day and time suits you - morning, afternoon or evening?"
CLOSE_POLITE = "Understood. Our delivery team will contact you directly if you need anything."
REDIRECT = "I can only help with your delivery - shall we fix a re-attempt?"
NO_PROMISE = "I cannot offer a discount or a refund. I can book a re-attempt or arrange a return."


@dataclass
class Proposal:
    """FR-10.3 one open proposal, bound to a token and a deadline."""

    outcome: str
    payload: dict[str, Any]
    token: str
    expires_at: float


@dataclass
class Conversation:
    id: str
    awb: str
    language: str = "en"
    status: str = "open"
    proposal: Proposal | None = None
    reminder_sent: bool = False
    needs_human: bool = False
    # why the desk got it: "outage" clears itself on a good turn, "abuse" and
    # "conflict" stay until a person has looked
    handoff_reason: str = ""
    opted_out: bool = False
    outcome: str | None = None
    history: list[dict[str, str]] = field(default_factory=list)
    # fields collected over several turns, e.g. an address whose pincode was
    # rejected first and corrected next time round
    draft: dict[str, Any] = field(default_factory=dict)


def hand_off(conversation: Conversation, reason: str) -> None:
    """FR-5.4 put the thread in the human queue.

    The three fields move together and the first reason sticks, so a later
    failure cannot turn an abuse handoff into a self-clearing outage one.
    """
    conversation.needs_human = True
    conversation.status = "needs_human"
    conversation.handoff_reason = conversation.handoff_reason or reason


def hand_back(conversation: Conversation, status: str) -> None:
    """The desk is out of this thread: no flag, no reason, an explicit status."""
    conversation.needs_human = False
    conversation.handoff_reason = ""
    conversation.status = status


@dataclass
class Decision:
    """What the model read out of the customer's message."""

    intent: str = "unknown"
    reply: str = ""
    day_offset: int | None = None
    slot: str | None = None
    line1: str = ""
    landmark: str = ""
    city: str = ""
    pincode: str = ""
    reason: str = ""
    # the language and script the customer just wrote in, as the model read it
    language: str = ""


@dataclass
class Turn:
    """What the machine decided to do about it.

    `write` is (outcome, payload) for the caller to push to the TMS - it is
    only ever set after a confirmed proposal.
    """

    replies: list[str]
    write: tuple[str, dict[str, Any]] | None = None
    refusal: Codes | None = None
    needs_human: bool = False
    status: str | None = None
    # what the model read out of the message, kept so a failed run can be
    # diagnosed afterwards without replaying it
    decision: Decision | None = None


def mint_token(awb: str, outcome: str, payload: dict[str, Any], *, nonce: str | None = None) -> str:
    body = json.dumps(
        {
            "awb": awb,
            "outcome": outcome,
            "payload": payload,
            "nonce": nonce or secrets.token_hex(8),
        },
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(body.encode()).hexdigest()


def propose(
    conversation: Conversation,
    outcome: str,
    payload: dict[str, Any],
    *,
    now: float,
    ttl: float = TOKEN_TTL,
) -> Proposal:
    """Mint a proposal. Minting a second one invalidates the first token."""
    proposal = Proposal(
        outcome=outcome,
        payload=payload,
        token=mint_token(conversation.awb, outcome, payload),
        expires_at=now + ttl,
    )
    conversation.proposal = proposal
    return proposal


def consume(conversation: Conversation, *, now: float) -> tuple[Proposal | None, Codes | None]:
    """FR-10.3 single use: the proposal is spent the moment it is honoured."""
    proposal = conversation.proposal
    if proposal is None:
        return None, Codes.CONFIRMATION_REQUIRED
    if now > proposal.expires_at:
        conversation.proposal = None
        return None, Codes.CONFIRMATION_EXPIRED
    conversation.proposal = None
    return proposal, None


def reminder(conversation: Conversation) -> str | None:
    """FR-3.8 exactly one reminder, and never to a closed or opted-out thread."""
    if conversation.reminder_sent or conversation.opted_out or conversation.status != "open":
        return None
    conversation.reminder_sent = True
    return REMINDERS.get(conversation.language, REMINDERS["en"])


def _reply(decision: Decision, fallback: str) -> str:
    return decision.reply.strip() or fallback


def _write_done(proposal: Proposal, language: str) -> str:
    """FR-3.3 say what was actually written, never what the model hoped."""
    if proposal.outcome == "reattempt":
        payload = proposal.payload
        return say(
            "done_reattempt",
            language,
            day=day_label(date.fromisoformat(payload["date"])),
            slot=slot_word(payload["slot"], language),
        )
    return say(f"done_{proposal.outcome}", language)


def route_decision(
    conversation: Conversation,
    decision: Decision,
    *,
    today: date,
    now: float,
    pincode_result: PincodeResult | None = None,
) -> Turn:
    """FR-3.3 the routing table, in code.

    The model supplies the intent. Nothing that writes to the TMS happens
    here except through a proposal the customer then affirms.

    The caller must pass `pincode_result` for an address_update, or
    serviceability goes unchecked (D-3).
    """
    if conversation.opted_out:
        return Turn([], status="opted_out")

    intent = decision.intent

    if intent == "opt_out":
        # FR-6.4 a STOP is actioned at once, never held behind a confirmation
        conversation.opted_out = True
        conversation.status = "opted_out"
        conversation.proposal = None
        return Turn(
            [say("opt_out_done", conversation.language)],
            write=("opt_out", {}),
            status="opted_out",
        )

    if intent == "abuse":
        # FR-3.11 no argument, no write
        conversation.proposal = None
        hand_off(conversation, "abuse")
        return Turn([_reply(decision, CLOSE_POLITE)], needs_human=True, status="needs_human")

    if intent == "off_topic":
        # FR-3.12 steer back, stay open
        return Turn([_reply(decision, REDIRECT)], status="open")

    if intent == "discount":
        # FR-3.13 decline, and still offer a way forward
        return Turn([_reply(decision, NO_PROMISE)], status="open")

    if intent == "affirm":
        proposal, refusal = consume(conversation, now=now)
        if proposal is None:
            return Turn([say("ask_again", conversation.language)], refusal=refusal, status="open")
        if proposal.outcome == "reattempt":
            # the window moves at midnight: a booking proposed yesterday may be
            # out of it by the time the customer says yes
            target = date.fromisoformat(proposal.payload["date"])
            refusal = check_reattempt_date(target, today)
            if refusal is not None:
                conversation.proposal = None
                alternative = suggest_valid_date(target, today)
                return Turn(
                    [
                        say(
                            "date_not_possible",
                            conversation.language,
                            day=day_label(target),
                            alternative=day_label(alternative),
                        )
                    ],
                    refusal=refusal,
                    status="open",
                )
        conversation.status = "resolved"
        return Turn(
            [_write_done(proposal, conversation.language)],
            write=(proposal.outcome, proposal.payload),
            status="resolved",
        )

    if intent == "deny":
        conversation.proposal = None
        return Turn([say("ask_when", conversation.language)], status="open")

    if intent == "reattempt":
        # The same accumulation applies: a customer may answer "which day?"
        # and "which slot?" in two separate messages. The day is stored as an
        # absolute date the moment it is heard: "tomorrow" said before IST
        # midnight is still the next day after midnight, not the day after.
        if decision.day_offset is not None:
            conversation.draft["date"] = resolve_date(decision.day_offset, today).isoformat()
        elif conversation.draft.get("date") is None and conversation.draft.get("day_offset"):
            conversation.draft["date"] = resolve_date(
                conversation.draft["day_offset"], today
            ).isoformat()
        if decision.slot in SLOTS:
            conversation.draft["slot"] = decision.slot
        slot = conversation.draft.get("slot")
        if not conversation.draft.get("date") or slot not in SLOTS:
            # the customer is changing the booking: the old proposal must not
            # be there for a later "yes" to confirm
            conversation.proposal = None
            return Turn([say("ask_when", conversation.language)], status="open")
        target = date.fromisoformat(conversation.draft["date"])
        refusal = check_reattempt_date(target, today)
        if refusal is not None:
            alternative = suggest_valid_date(target, today)
            # the model does not know the date was refused - never let it say
            # "we will schedule it" about a Sunday
            return Turn(
                [
                    say(
                        "date_not_possible",
                        conversation.language,
                        day=day_label(target),
                        alternative=day_label(alternative),
                    )
                ],
                refusal=refusal,
                status="open",
            )
        propose(
            conversation,
            "reattempt",
            {"date": target.isoformat(), "slot": slot},
            now=now,
        )
        conversation.draft = {}
        return Turn(
            [
                say(
                    "confirm_reattempt",
                    conversation.language,
                    day=day_label(target),
                    slot=slot_word(slot, conversation.language),
                )
            ],
            status="open",
        )

    if intent == "address_update":
        # A revision is not a confirmation: clear the pending address proposal
        # so a later "yes correct" cannot write the address they just changed.
        if conversation.proposal is not None and conversation.proposal.outcome == "address_update":
            # a correction arrives after the address was proposed: keep what we
            # already know so the revision is a small edit, not a fresh form
            for key in ("line1", "landmark", "city", "pincode"):
                held = conversation.proposal.payload.get(key)
                if held and not conversation.draft.get(key):
                    conversation.draft[key] = held
        conversation.proposal = None
        # The customer often answers in pieces: the address first, then a
        # corrected pincode after we reject a truncated one. Keep what we
        # have already been told instead of re-asking for the whole thing.
        for key in ("line1", "landmark", "city", "pincode"):
            value = getattr(decision, key)
            if value:
                conversation.draft[key] = value
        address = Address(
            line1=conversation.draft.get("line1", ""),
            landmark=conversation.draft.get("landmark", ""),
            city=conversation.draft.get("city", ""),
            pincode=conversation.draft.get("pincode", ""),
        )
        refusal = check_address(address)
        if refusal is None and pincode_result is not None:
            refusal = check_pincode(pincode_result)
        if refusal is Codes.PINCODE_UNSERVICEABLE:
            # FR-9.1 say it in so many words, and name the pincode, instead of
            # leaving the customer to guess why we asked again
            return Turn(
                [
                    say(
                        "pin_unserviceable",
                        conversation.language,
                        pincode=address.pincode,
                    )
                ],
                refusal=refusal,
                status="open",
            )
        if refusal is Codes.PINCODE_INVALID:
            # the model thanked the customer for a five digit pincode while the
            # write was silently refused - say what is actually wrong
            return Turn(
                [say("pin_invalid", conversation.language, pincode=address.pincode)],
                refusal=refusal,
                status="open",
            )
        if refusal is not None:
            missing = missing_address_fields(address)
            reply = (
                address_need(conversation.language, missing)
                if 0 < len(missing) < 3
                else say("address_incomplete", conversation.language)
            )
            return Turn([reply], refusal=refusal, status="open")
        propose(
            conversation,
            "address_update",
            {
                "line1": address.line1,
                "landmark": address.landmark,
                "city": address.city,
                "pincode": address.pincode,
            },
            now=now,
        )
        conversation.draft = {}
        return Turn(
            [
                say(
                    "confirm_address",
                    conversation.language,
                    line1=address.line1,
                    city=address.city,
                    pincode=address.pincode,
                    landmark=address.landmark,
                )
            ],
            status="open",
        )

    if intent == "prepaid":
        propose(conversation, "prepaid", {}, now=now)
        return Turn([say("confirm_prepaid", conversation.language)], status="open")

    if intent == "rto":
        propose(
            conversation,
            "rto",
            {"reason": decision.reason or "customer refused"},
            now=now,
        )
        return Turn([say("confirm_rto", conversation.language)], status="open")

    return Turn([_reply(decision, ASK_WHEN)], status="open")


def extraction_messages(
    context: dict[str, Any],
    conversation: Conversation,
    text: str,
    *,
    today: date,
    brand: Any = None,
) -> list[dict[str, str]]:
    """FR-3.2 the prompt. Everything identifying is already gone (FR-6.1)."""
    # FR-6.1 the payload holds the address and pincode - the model only needs
    # to know that something is waiting, not what the values are
    pending = (
        f"Pending proposal, awaiting a yes or no: {conversation.proposal.outcome}."
        if conversation.proposal
        else "No proposal is pending."
    )
    voice = (
        f"You are writing for {brand.display_name}. Brand voice: {brand.tone}.\n"
        if brand is not None
        else ""
    )
    system = (
        "You handle a failed cash-on-delivery delivery for an Indian courier brand.\n"
        + voice
        + "Reply with JSON only, no prose:\n"
        '{"intent": str, "reply": str, "language": str, "day_offset": int|null, '
        '"slot": str|null, "line1": str, "landmark": str, "city": str, "pincode": str, '
        '"reason": str}\n'
        f"intent is one of: {', '.join(INTENTS)}.\n"
        f"language is what the customer just wrote in: one of {', '.join(LANGUAGES)}. "
        "ta is Tamil script, tanglish is Tamil typed in Latin letters, hi is Hindi in "
        "Devanagari, hinglish is Hindi typed in Latin letters, en is English.\n"
        "Words both languages use (kal, delivery, morning, evening, ok, yes) say "
        "nothing about the language. Hindi words: kal, subah, shaam, pata nahi, "
        "chahiye, nahi, ghar, mujhe, ya. Tamil words: naalaiku, venum, vendam, illa, "
        "pannunga, saayankalam, enaku, veetla. Being unsure about the day or the slot is "
        "not ambiguous language: 'kal shaam ya subah, pata nahi' is hinglish. Repeat the "
        "language already in use only when the message has no word from any language, "
        "like ok, hmm or a thumbs up.\n"
        f"Today is {today.isoformat()} in India. day_offset: 0 today, 1 tomorrow, "
        "2 the day after, 3 in three days.\n"
        "slot is one of: morning, afternoon, evening.\n"
        "Answer in the language and script the customer just used, not the one in the "
        "shipment context. Keep it short and warm like a WhatsApp message: at most two "
        "short sentences, at most one question.\n"
        "You are an automated assistant for the brand - never say or imply that you are "
        "a person or an agent on the desk.\n"
        "Do not state anything about the parcel that is not in the shipment context: "
        "no items, no phone or door status, no courier remark.\n"
        "Never promise a refund, a discount or free delivery. If asked for one, say you "
        "cannot and offer a re-attempt or a return instead.\n"
        "You cannot see or read out the delivery address or pincode. If the customer asks "
        "what address is on file, intent is address_query and reply stays empty - the "
        "system answers that one itself.\n"
        "If the customer swears or abuses the service, intent is abuse and reply stays "
        "courteous. If the message is unrelated to the parcel, intent is off_topic.\n"
        "Three different endings do not collapse. Cancel it, return it or I never "
        "ordered this is rto - the parcel goes back. STOP, unsubscribe or do not "
        "message me is opt_out - we stop writing to them.\n"
        "If the customer agrees with the pending proposal, intent is affirm. If they "
        "reject it, intent is deny. If the message names a day or a slot, intent is "
        "reattempt even when it also says yes - only use affirm when a proposal is "
        "pending and the message adds nothing new.\n"
        "People type fast and mix languages. Some romanised forms: naalaiku or kal is "
        "tomorrow, kaalaila or subah is morning, saayankalam or shaam is evening, "
        "veetla illa or ghar pe nahi tha means nobody was home, enaku vendam or mujhe "
        "nahi chahiye is a refusal."
    )
    user = (
        f"Shipment context: {json.dumps(context, ensure_ascii=False)}\n"
        f"{pending}\n"
        f"Customer ({conversation.language}) says: {text}"
    )
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


def _extract_json(raw: str) -> dict[str, Any] | None:
    """Pull the JSON object out of a reply that may be fenced or wrapped in prose.

    Gemini's compatibility layer does not always honour `response_format`, and
    models wrap JSON in ``` fences often enough that a bare json.loads loses
    the whole turn.
    """
    text = raw.strip() if isinstance(raw, str) else ""
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end <= start:
        return None
    try:
        body = json.loads(text[start : end + 1])
    except ValueError:
        return None
    return body if isinstance(body, dict) else None


def _coerce_offset(value: Any) -> int | None:
    """Models return numbers as strings often enough to matter.

    NaN and infinity are rejected outright: they parse as floats and used to
    raise on the int() call, which turned a bad model answer into a 500.
    """
    if isinstance(value, bool):
        return None
    if isinstance(value, int | float):
        return int(value) if math.isfinite(value) else None
    if isinstance(value, str):
        text = value.strip().lstrip("+")
        if text.isdigit():
            return int(text)
    return None


def _coerce_intent(value: Any) -> str:
    text = str(value or "unknown").strip().lower().replace("-", "_").replace(" ", "_")
    return text if text in INTENTS else "unknown"


def _coerce_slot(value: Any) -> str | None:
    text = str(value or "").strip().lower()
    for slot in SLOTS:
        if slot in text:
            return slot
    return None


LANGUAGES = ("en", "hinglish", "hi", "tanglish", "ta")

TAMIL_SCRIPT = re.compile(r"[\u0b80-\u0bff]")
DEVANAGARI = re.compile(r"[\u0900-\u097f]")


# Cues for the two romanised languages. Kept short on purpose: this is a
# tie-break for when the model contradicts the words in front of it, not a
# language detector. Anything the model gets right needs no entry here.
HINDI_CUES = frozenset(
    {
        "kal",
        "subah",
        "shaam",
        "sham",
        "dopahar",
        "raat",
        "aaj",
        "parso",
        "pata",
        "nahi",
        "nahin",
        "nhi",
        "chahiye",
        "chahiya",
        "ghar",
        "ya",
        "mujhe",
        "mera",
        "meri",
        "karo",
        "kardo",
        "dijiye",
        "bhejo",
        "paise",
        "hai",
        "hain",
        "tha",
        "thi",
        "haan",
        "theek",
        "thik",
        "sahi",
        "galat",
        "bhai",
        "kitna",
        "kab",
        "kaise",
    }
)
TAMIL_CUES = frozenset(
    {
        "naalaiku",
        "naalai",
        "naalaikku",
        "enaku",
        "enakku",
        "naan",
        "neenga",
        "venum",
        "vendam",
        "pannunga",
        "pannava",
        "panren",
        "pannitten",
        "panniyachu",
        "vaanga",
        "vaango",
        "vanakkam",
        "saayankalam",
        "sayankalam",
        "kaalaila",
        "kalaila",
        "maalai",
        "madhiyana",
        "veetla",
        "illa",
        "aama",
        "aamaa",
        "seri",
        "sari",
        "romba",
        "nalla",
        "irukku",
        "anuppunga",
        "anuppadheenga",
        "podhum",
        "enna",
        "epdi",
        "evlo",
        "yaaru",
    }
)
# Words that only English uses. "ok", "yes", "no" and "thanks" are deliberately
# absent: they are said in every language and must not move the thread.
ENGLISH_CUES = frozenset(
    {
        "tomorrow",
        "today",
        "afternoon",
        "morning",
        "evening",
        "night",
        "please",
        "address",
        "delivery",
        "deliver",
        "order",
        "house",
        "number",
        "pincode",
        "landmark",
        "cancel",
        "return",
        "refund",
        "discount",
        "payment",
        "pay",
        "what",
        "when",
        "where",
        "why",
        "how",
        "the",
        "is",
        "are",
        "was",
        "my",
        "that",
        "this",
        "for",
        "and",
        "not",
        "don't",
        "dont",
        "want",
        "need",
        "call",
        "office",
        "home",
        "send",
        "back",
        "take",
        "come",
        "change",
        "update",
        "help",
        "know",
        "give",
        "can",
        "could",
        "would",
        "you",
    }
)
WORD = re.compile(r"[a-z]+")

DAY_WORDS = frozenset(
    {
        "today",
        "tomorrow",
        "tmrw",
        "tomorow",
        "kal",
        "aaj",
        "parso",
        "din",
        "monday",
        "tuesday",
        "wednesday",
        "thursday",
        "friday",
        "saturday",
        "sunday",
        "somvar",
        "mangalvar",
        "budhvar",
        "guruvar",
        "shukravar",
        "shanivar",
        "ravivar",
        "naalaiku",
        "naalai",
        "naalaikku",
        "innaiku",
        "indru",
        "இன்று",
        "நாளை",
        "आज",
        "कल",
        "परसों",
    }
)
DATE_RE = re.compile(
    r"\b\d{1,2}(?:st|nd|rd|th)\b"
    r"|\b\d{1,2}[/-]\d{1,2}\b"
    r"|\b\d{4}-\d{2}-\d{2}\b"
    r"|\b\d{1,2}\s+(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)\b",
    re.IGNORECASE,
)


def names_a_day(text: str) -> bool:
    """Did the customer actually say a day? "morning would be good" did not."""
    if DATE_RE.search(text or ""):
        return True
    lowered = (text or "").lower()
    if set(WORD.findall(lowered)) & DAY_WORDS:
        return True
    return any(word in lowered for word in DAY_WORDS if not word.isascii())


def _cue_language(text: str) -> str:
    """What the customer's own words point at, or "" when they point nowhere.

    Script first. Then the romanised cue words - Hindi or Tamil beats English
    because a Hinglish or Tanglish speaker mixes English words into every
    sentence. English wins only when neither is present.
    """
    if not text:
        return ""
    if TAMIL_SCRIPT.search(text):
        return "ta"
    if DEVANAGARI.search(text):
        return "hi"

    words = set(WORD.findall(text.lower()))
    tamil = len(words & TAMIL_CUES)
    hindi = len(words & HINDI_CUES)
    if tamil != hindi:
        return "tanglish" if tamil > hindi else "hinglish"
    if tamil:
        return ""
    if words & ENGLISH_CUES:
        return "en"
    return ""


def settle_language(language: str, text: str, current: str) -> str:
    """The language the next reply goes out in.

    The customer's own words decide: the script, then the cue words. The
    model's reading is only a hint - a message that says "reply in Tanglish"
    is not written in Tanglish, and an English sentence stays English even if
    the model called it something else. A message with no cue at all ("ok")
    keeps the language already in use.
    """
    cue = _cue_language(text)
    if cue:
        return cue
    if not language:
        return current
    # nothing in the text to go on: keep the thread's language
    return current


def _coerce_language(value: Any) -> str:
    """One of the five we answer in, or empty when the model said something else."""
    text = str(value or "").strip().lower()
    if text in LANGUAGES:
        return text
    if "tamil" in text or "tanglish" in text:
        return "tanglish" if "tanglish" in text or "roman" in text else "ta"
    if "hindi" in text or "devanagari" in text:
        return "hinglish" if "roman" in text or "hinglish" in text else "hi"
    if text.startswith("en"):
        return "en"
    return ""


MODEL_TOKEN_RE = re.compile(r"__[A-Z]+\d+__")


def _coerce_pincode(value: Any) -> str:
    """Digits only: models like to answer "560038." or "560038,".

    A placeholder from the masking layer (FR-6.1) is passed through untouched so
    the real pincode can be put back once the model has been read.
    """
    text = str(value or "").strip()
    if MODEL_TOKEN_RE.fullmatch(text):
        return text
    return "".join(char for char in text if char.isdigit())


LANDMARK_PREFIXES = ("near ", "next to ", "opposite ", "behind ", "beside ", "close to ")
LANDMARK_SUFFIXES = (
    " ke paas",
    " ke pass",
    " ke samne",
    " ke saamne",
    " के पास",
    " அருகில் உள்ள",
    " அருகில்",
)


def _coerce_landmark(value: Any) -> str:
    """Drop the relational words: the field is "SBI ATM", not "near SBI ATM"."""
    text = str(value or "").strip()
    lowered = text.lower()
    for prefix in LANDMARK_PREFIXES:
        if lowered.startswith(prefix):
            text = text[len(prefix) :].strip()
            lowered = text.lower()
    for suffix in LANDMARK_SUFFIXES:
        if lowered.endswith(suffix):
            text = text[: -len(suffix)].strip()
            lowered = text.lower()
    return text


def _tidy_line1(line1: str, landmark: str) -> str:
    """Drop a trailing landmark clause: models repeat it inside the street line."""
    if not line1 or not landmark:
        return line1
    parts = [part.strip() for part in line1.split(",")]
    if len(parts) < 2:
        return line1
    tail = parts[-1]
    lowered = tail.lower()
    if landmark.lower() not in lowered:
        return line1
    relational = any(lowered.startswith(p) for p in LANDMARK_PREFIXES) or any(
        lowered.endswith(s) for s in LANDMARK_SUFFIXES
    )
    return ", ".join(parts[:-1]) if relational else line1


def parse_decision(raw: str) -> Decision:
    """Read the model's JSON, and survive it being wrong."""
    body = _extract_json(raw)
    if body is None:
        return Decision(reply=(raw or "").strip() if isinstance(raw, str) else "")
    try:
        return _decision_from(body)
    except (TypeError, ValueError):
        # a field of the wrong shape is a bad answer, not a 500
        return Decision(intent="unknown")


def _decision_from(body: dict[str, Any]) -> Decision:

    landmark = _coerce_landmark(body.get("landmark"))
    line1 = str(body.get("line1") or "").strip()

    return Decision(
        intent=_coerce_intent(body.get("intent")),
        reply=str(body.get("reply") or "").strip(),
        day_offset=_coerce_offset(body.get("day_offset")),
        slot=_coerce_slot(body.get("slot")),
        line1=_tidy_line1(line1, landmark),
        landmark=landmark,
        city=str(body.get("city") or "").strip(),
        pincode=_coerce_pincode(body.get("pincode")),
        reason=str(body.get("reason") or "").strip(),
        language=_coerce_language(body.get("language")),
    )
