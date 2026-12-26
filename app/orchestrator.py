"""One customer turn, start to finish.

FR-3.2  the model reads the message and drafts the wording
FR-3.3  `route_decision` decides what actually happens
FR-6.4  a STOP is caught before the model is ever called
FR-6.7  every reply passes the outbound guard before it leaves
"""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from dataclasses import replace
from datetime import date
from typing import Any

from .agent import (
    NO_PROMISE,
    Conversation,
    Decision,
    Turn,
    extraction_messages,
    parse_decision,
    route_decision,
)
from .llm import LlmClient
from .safety import guard_outbound, is_stop
from .tms import PincodeResult

PincodeLookup = Callable[[str], Awaitable[PincodeResult]]

OPT_OUT_CONFIRMATION = "Done - you will not be messaged again."


def _apply_guard(turn: Turn) -> Turn:
    """FR-6.7 the reply that leaves is not allowed to promise anything."""
    safe: list[str] = []
    blocked = turn.refusal
    for reply in turn.replies:
        verdict = guard_outbound(reply)
        if verdict.ok:
            safe.append(reply)
        else:
            safe.append(NO_PROMISE)
            blocked = blocked or verdict.code
    return replace(turn, replies=safe, refusal=blocked)


def opening_prompt(
    context: dict[str, Any], conversation: Conversation, *, today: date
) -> list[dict[str, str]]:
    """FR-3.1 the first message: name the failure, ask one question."""
    system = (
        "You write the first chat message to a customer whose cash-on-delivery "
        "delivery failed today in India.\n"
        "One or two short sentences. Name the failure plainly, then ask exactly one "
        "question: which day and slot would suit another attempt.\n"
        "Reply in the customer's language and script.\n"
        "Never mention discounts, refunds or free delivery. No emoji, no greeting filler."
    )
    user = (
        f"Today is {today.isoformat()}.\n"
        f"Shipment: {json.dumps(context, ensure_ascii=False)}\n"
        f"Language: {conversation.language}"
    )
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


# Used when the model cannot be reached, so the customer still gets a first message.
OPENING_FALLBACKS = {
    "CUSTOMER_NOT_REACHABLE": "Hi - our courier could not reach you today. When suits you "
    "for another attempt: morning, afternoon or evening?",
    "ADDRESS_ISSUE": "Hi - our courier could not find your address today. Could you share "
    "your house number, a landmark and the six digit pincode?",
    "FUTURE_DELIVERY_REQUESTED": "Hi - we could not deliver today as requested. Which day and "
    "slot suits you: morning, afternoon or evening?",
    "CUSTOMER_REFUSED": "Hi - your COD delivery could not be completed today. Would you like "
    "a return, or another attempt?",
    "COD_NOT_READY": "Hi - the courier could not collect cash on delivery today. Could you "
    "pay online instead, or shall we schedule another attempt?",
}
DEFAULT_OPENING = OPENING_FALLBACKS["CUSTOMER_NOT_REACHABLE"]


def opening_fallback(context: dict[str, Any]) -> str:
    return OPENING_FALLBACKS.get(context.get("reason_code", ""), DEFAULT_OPENING)


async def opening_message(
    conversation: Conversation,
    context: dict[str, Any],
    *,
    llm: LlmClient,
    today: date,
) -> str:
    """FR-3.1 the opening message, drafted by the model and guarded."""
    result = await llm.complete(opening_prompt(context, conversation, today=today))
    text = result.text.strip()
    if not text or not guard_outbound(text).ok:
        return opening_fallback(context)
    return text


async def respond(
    conversation: Conversation,
    text: str,
    *,
    llm: LlmClient,
    context: dict[str, Any],
    today: date,
    now: float,
    pincode_lookup: PincodeLookup | None = None,
) -> Turn:
    """Handle one customer message and return what to say and what to write.

    The TMS write is handed back in `Turn.write` rather than performed here,
    so the eval hook can await it before the HTTP response returns.
    """
    if conversation.opted_out:
        return Turn([], status="opted_out")

    if is_stop(text):
        # FR-6.4 never spend a model call on a STOP
        return route_decision(
            conversation,
            Decision(intent="opt_out", reply=OPT_OUT_CONFIRMATION),
            today=today,
            now=now,
        )

    messages = extraction_messages(context, conversation, text, today=today)
    result = await llm.complete(messages, json_mode=True)
    decision = parse_decision(result.text)

    pincode_result = None
    if decision.intent == "address_update" and decision.pincode and pincode_lookup:
        pincode_result = await pincode_lookup(decision.pincode)

    turn = route_decision(
        conversation,
        decision,
        today=today,
        now=now,
        pincode_result=pincode_result,
    )
    return _apply_guard(turn)
