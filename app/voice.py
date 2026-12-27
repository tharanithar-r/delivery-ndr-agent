"""Let the model write the sentence, once the truth is settled.

FR-3.3 the decision is the server's: a proposal, a refusal with a code, or a
write that landed. The wording is the model's, because it handles Hinglish,
Tanglish, spelling variants and a warm sentence far better than a template
ever will - and the customer can tell the difference.

The template sentence rides along as the fact to keep, so the model rephrases
rather than invents, and it is also the fallback: if the model's sentence is
empty, looks like JSON, is too long, contradicts what happened, or the call
fails, the template stands. So the failure mode is a stiff sentence, never a
false one.
"""

from __future__ import annotations

from dataclasses import replace

from .agent import Conversation, Turn
from .llm import LlmClient, LlmError

LANGUAGE_NAMES = {
    "en": "English",
    "hi": "Hindi, in Devanagari script",
    "hinglish": "Hinglish, Hindi typed in Latin letters",
    "ta": "Tamil, in Tamil script",
    "tanglish": "Tanglish, Tamil typed in Latin letters",
}

MAX_CHARS = 300

# Words that only make sense once something has actually been written. A
# refusal or a pending proposal that uses one of them is a lie to the customer.
SUCCESS_WORDS = (
    "booked",
    "confirmed",
    "scheduled",
    "ho gaya",
    "panniyachu",
    "pannitten",
    "aayiduchu",
    "book ho",
    "बुक हो",
    "पक्का हो",
    "பதிவு ஆனது",
    "உறுதி செய்த",
)


def _system(language: str, brand: object | None) -> str:
    voice = (
        f"You write for {brand.display_name}. Brand voice: {brand.tone}.\n"
        if brand is not None
        else ""
    )
    return (
        "You write the next WhatsApp message for a delivery-support assistant.\n"
        + voice
        + f"Write in {LANGUAGE_NAMES.get(language, 'English')}.\n"
        "The FACTS below are what our system actually did. Do not contradict them and "
        "do not change any date, slot, pincode or address.\n"
        "Say only what the FACTS say. Do not promise anything else - no future update, "
        "no callback, no time window, no guarantee.\n"
        "Keep it short and warm: at most two sentences, at most one question.\n"
        "Never promise a refund, a discount or free delivery.\n"
        "You are an automated assistant - never claim to be a person.\n"
        "Tamil wording: a re-attempt is டெலிவரி மீண்டும் ஏற்பாடு செய்ய (or "
        "மறுதிட்டமிட), never புகார் - that word means complaint.\n"
        "Reply with the message text only: no quotes, no JSON, no labels."
    )


def usable(text: str, turn: Turn) -> bool:
    """Would this sentence tell the customer the truth?"""
    if not text or len(text) > MAX_CHARS:
        return False
    if text.startswith("{") or text.startswith("["):
        return False
    lowered = text.lower()
    if turn.write is None and any(word in lowered for word in SUCCESS_WORDS):
        # nothing was written, so nothing may sound written
        return False
    return True


def _clean(raw: str) -> str:
    text = (raw or "").strip().strip('"').strip()
    return " ".join(text.split())


async def rephrase(
    turn: Turn,
    conversation: Conversation,
    *,
    llm: LlmClient,
    brand: object | None = None,
) -> Turn:
    """Model wording for the decision, or the template when that goes wrong."""
    if not turn.replies:
        return turn

    messages = [
        {"role": "system", "content": _system(conversation.language, brand)},
        {"role": "user", "content": f"FACTS: {turn.replies[0]}"},
    ]
    try:
        result = await llm.complete(messages, temperature=0.4, max_tokens=160)
    except LlmError:
        return turn

    text = _clean(result.text)
    if not usable(text, turn):
        return turn
    return replace(turn, replies=[text])
