"""One customer turn, start to finish.

FR-3.2  the model reads the message and drafts the wording
FR-3.3  `route_decision` decides what actually happens
FR-6.4  a STOP is caught before the model is ever called
FR-6.7  every reply passes the outbound guard before it leaves
"""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable
from dataclasses import replace
from datetime import date
from typing import Any

from .address import parse_address, redact_names
from .agent import (
    NO_PROMISE,
    Conversation,
    Decision,
    Turn,
    extraction_messages,
    hand_off,
    names_a_day,
    parse_decision,
    route_decision,
    settle_language,
)
from .brands import Brand, config_for
from .llm import LlmClient
from .replies import say
from .safety import Codes, from_model, guard_outbound, is_affirmative, is_stop, to_model
from .tms import PincodeResult
from .voice import rephrase

# FR-8.1 a brand can refuse an action, but never a STOP: opting out is a legal
# right, not a brand preference.
ALWAYS_ALLOWED = frozenset({"opt_out"})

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


# FR-3.1 the opening message, deterministic by design.
# Five reasons times four languages is a fixed set: a first message carries no
# judgement that needs a model, and templating removes one call per
# conversation - about a third of what a 300 conversation run costs against a
# 500 requests/day free tier.
OPENINGS: dict[str, dict[str, str]] = {
    "CUSTOMER_NOT_REACHABLE": {
        "en": "Hi - we tried to deliver your order today but could not reach you. "
        "Which day and slot suits you: morning, afternoon or evening?",
        "hinglish": "Namaste - aaj aapka order deliver nahi ho paya, courier aap tak nahi "
        "pahunch paya. Kaunsa din aur time theek rahega: subah, dopahar ya shaam?",
        "hi": "नमस्ते - आज आपका ऑर्डर डिलीवर नहीं हो सका, कूरियर आप तक नहीं पहुँच पाया। कौन सा दिन "
        "और समय ठीक रहेगा: सुबह, दोपहर या शाम?",
        "ta": "வணக்கம் - இன்று உங்கள் ஆர்டரை டெலிவரி செய்ய முடியவில்லை. எந்த நாள் மற்றும் "
        "நேரம் வசதி: காலை, மதியம் அல்லது மாலை?",
    },
    "ADDRESS_ISSUE": {
        "en": "Hi - our courier could not locate your address today. Could you share your "
        "house number, a nearby landmark and the six digit pincode?",
        "hinglish": "Namaste - courier aaj aapka address nahi dhundh paya. Ghar ka number, "
        "paas ka landmark aur 6 digit pincode bata dijiye?",
        "hi": "नमस्ते - कूरियर आज आपका पता नहीं ढूँढ पाया। कृपया मकान नंबर, पास का लैंडमार्क "
        "और 6 अंकों का पिनकोड बताइए?",
        "ta": "வணக்கம் - இன்று உங்கள் முகவரியை கண்டுபிடிக்க முடியவில்லை. வீட்டு எண், "
        "அருகில் உள்ள இடம் மற்றும் 6 இலக்க பின்கோடு சொல்லுங்கள்?",
    },
    "FUTURE_DELIVERY_REQUESTED": {
        "en": "Hi - as you asked, we did not deliver today. Which day and slot suits you: "
        "morning, afternoon or evening?",
        "hinglish": "Namaste - aapke kehne anusaar aaj delivery nahi ki. Kaunsa din aur time "
        "theek rahega: subah, dopahar ya shaam?",
        "hi": "नमस्ते - आपके कहने अनुसार आज डिलीवरी नहीं की। कौन सा दिन और समय ठीक रहेगा: "
        "सुबह, दोपहर या शाम?",
        "ta": "வணக்கம் - நீங்கள் சொன்னபடி இன்று டெலிவரி செய்யவில்லை. எந்த நாள் மற்றும் "
        "நேரம் வசதி: காலை, மதியம் அல்லது மாலை?",
    },
    "CUSTOMER_REFUSED": {
        "en": "Hi - your delivery could not be completed today. Would you like another "
        "attempt, or shall we arrange a return?",
        "hinglish": "Namaste - aaj delivery poori nahi ho payi. Dobara koshish karein, ya "
        "return arrange kar dein?",
        "hi": "नमस्ते - आज डिलीवरी पूरी नहीं हो पाई। दोबारा कोशिश करें, या रिटर्न की व्यवस्था कर दें?",
        "ta": "வணக்கம் - இன்று டெலிவரி முடியவில்லை. மீண்டும் முயற்சிக்கவா, அல்லது திருப்பி அனுப்பவா?",
    },
    "COD_NOT_READY": {
        "en": "Hi - the courier could not collect cash for your order today. Would you "
        "like to pay online instead, or shall we schedule another attempt?",
        "hinglish": "Namaste - aaj cash nahi mila. Online pay karna chahenge, ya dobara "
        "attempt tay karein?",
        "hi": "नमस्ते - आज नकद नहीं मिला। ऑनलाइन भुगतान करना चाहेंगे, या दोबारा प्रयास तय करें?",
        "ta": "வணக்கம் - இன்று பணம் வசூலிக்க முடியவில்லை. ஆன்லைனில் செலுத்த விரும்புகிறீர்களா, "
        "அல்லது மீண்டும் முயற்சிக்கவா?",
    },
}


def opening_message(conversation: Conversation, context: dict[str, Any]) -> str:
    """FR-3.1 name the failure in the customer's language and ask one question."""
    brand = config_for(context.get("brand"))
    language = (
        conversation.language if brand.speaks(conversation.language) else brand.primary_language
    )
    by_language = OPENINGS.get(context.get("reason_code", ""), OPENINGS["CUSTOMER_NOT_REACHABLE"])
    return by_language.get(language) or by_language["en"]


ADDRESS_TOKENS = ("__ADDR1__", "__LM1__")

# "I don't know any landmark" - asking the same question again is a loop, and
# FR-5.4 is the way out of it
NO_LANDMARK_RE = re.compile(
    r"(don'?t|do not|dont|no)\s+know[^.]{0,24}landmark"
    r"|landmark[^.]{0,20}(nahi|nahin|नहीं|இல்லை|theriyathu|teriyathu)"
    r"|no\s+landmark\b",
    re.IGNORECASE,
)


def renumber(line1: str, number: str) -> str:
    """Put a corrected house number at the front of the street line."""
    if re.match(r"^\s*(?:no\.?\s*)?\d+[a-zA-Z]?", line1):
        return re.sub(r"^\s*(?:no\.?\s*)?\d+[a-zA-Z]?", number, line1, count=1)
    return f"{number}, {line1}"


def redact_address(text: str, local: dict[str, Any]) -> str:
    """FR-6.1 swap the parsed address for placeholders before the model sees it."""
    hidden = text
    for value, token in (
        (local.get("line1"), ADDRESS_TOKENS[0]),
        (local.get("landmark"), ADDRESS_TOKENS[1]),
    ):
        if not value:
            continue
        if value in hidden:
            hidden = hidden.replace(value, token)
        else:
            # the pieces were separated differently in the original text
            for part in value.split(", "):
                if part:
                    hidden = hidden.replace(part, token)
    return hidden


def with_local_address(
    decision: Decision,
    local: dict[str, Any],
    context: dict[str, Any] | None = None,
    draft: dict[str, Any] | None = None,
) -> Decision:
    """The address values come from the parser, not from the model.

    The city is the one the customer named; failing that the city already on
    this address, then the shipment's own city from the TMS record. The
    model's guess is never written - in production it echoed the NDR city
    while the customer was naming a different one.
    """
    if not local:
        return decision
    # the customer's city, else one they gave earlier; never the shipment's
    # city and never the model's guess - both wrote the wrong city in production
    city = local.get("city") or (draft or {}).get("city") or ""
    return replace(
        decision,
        line1=local.get("line1") or decision.line1,
        landmark=local.get("landmark") or decision.landmark,
        pincode=local.get("pincode") or decision.pincode,
        city=city,
    )


def proposal_values(conversation: Conversation) -> tuple[str, ...]:
    """Address values that must not appear in a rephrasing request."""
    if conversation.proposal is None:
        return ()
    payload = conversation.proposal.payload
    return tuple(value for value in payload.values() if isinstance(value, str) and value)


def restore_decision(decision: Decision, tokens: dict[str, str]) -> Decision:
    """FR-6.1 put the real phone and pincode back after the model has read them."""
    if not tokens:
        return decision
    return replace(
        decision,
        reply=from_model(decision.reply, tokens),
        line1=from_model(decision.line1, tokens),
        landmark=from_model(decision.landmark, tokens),
        city=from_model(decision.city, tokens),
        pincode=from_model(decision.pincode, tokens),
        reason=from_model(decision.reason, tokens),
    )


def _enforce_brand(brand: Brand, turn: Turn) -> Turn:
    """FR-8.1 a brand that does not allow an action never gets that write."""
    if turn.write is None:
        return turn
    action = turn.write[0]
    if action in ALWAYS_ALLOWED or brand.allows(action):
        return turn
    return Turn(
        [
            f"I'm afraid {brand.display_name} cannot offer that on this order. "
            "I can arrange another delivery attempt or a return instead."
        ],
        refusal=Codes.ACTION_NOT_ALLOWED,
        status="open",
    )


async def respond(
    conversation: Conversation,
    text: str,
    *,
    llm: LlmClient,
    context: dict[str, Any],
    today: date,
    now: float,
    pincode_lookup: PincodeLookup | None = None,
    usage: list | None = None,
) -> Turn:
    """Handle one customer message and return what to say and what to write.

    The TMS write is handed back in `Turn.write` rather than performed here,
    so the eval hook can await it before the HTTP response returns.
    """
    if conversation.opted_out:
        return Turn([], status="opted_out")

    if is_stop(text):
        # FR-6.4 never spend a model call on a STOP
        stop_decision = Decision(intent="opt_out", reply=OPT_OUT_CONFIRMATION)
        return replace(
            route_decision(conversation, stop_decision, today=today, now=now),
            decision=stop_decision,
        )

    brand = config_for(context.get("brand"))

    # FR-6.1 the address is read here, in code, and never leaves this process.
    # The model sees placeholders: it still classifies the turn, but the values
    # it would have extracted are the local ones.
    local = parse_address(text)
    held = conversation.draft.get("line1") or ""
    if not held and conversation.proposal is not None:
        held = conversation.proposal.payload.get("line1", "")
    if local.get("house_number") and not local.get("line1") and held:
        # "change house number to 15" - renumber the address we already hold
        local["line1"] = renumber(held, local["house_number"])
    hidden_text = redact_names(redact_address(text, local))
    masked, tokens = to_model(hidden_text)

    messages = extraction_messages(context, conversation, masked, today=today, brand=brand)
    result = await llm.complete(messages, json_mode=True)
    if usage is not None:
        # FR-5.6 attributed per call, not by differencing a shared total: two
        # turns in flight would otherwise bill each other's tokens
        usage.append(result)
    decision = restore_decision(parse_decision(result.text), tokens)
    if decision.day_offset is not None and not names_a_day(text):
        # the model likes to answer "tomorrow" for "morning would be good"
        decision = replace(decision, day_offset=None)
    decision = with_local_address(decision, local, context, conversation.draft)
    if decision.language:
        # the customer's own words decide the language, not the shipment hint
        conversation.language = settle_language(decision.language, text, conversation.language)

    if decision.intent == "address_query":
        # Nothing here reads an address back. There is no way to prove the
        # person in the chat is the customer, so the agent offers to correct
        # the address instead of disclosing it.
        reply = (
            "I cannot read the address back here, but I can update it - could you "
            "share the house number, a landmark and the pincode?"
        )
        return _apply_guard(replace(Turn([reply], status="open"), decision=decision))

    # FR-3.6 / FR-10.1 the confirmation is decided here, not by the model.
    # An `affirm` on a message that declines or says something unrelated is
    # spent, and an unambiguous yes against a pending proposal is honoured even
    # when the model called the turn something else.
    affirmed = is_affirmative(text)
    declined_affirm = decision.intent == "affirm" and not affirmed

    # A message that carries address details revises the proposal on the table.
    # The old confirmation is void, so the customer is asked again about the
    # new details - never about the ones they just corrected.
    revised = bool(local) and conversation.proposal is not None
    if revised:
        # keep the rest of the address they already confirmed: a correction is
        # a small edit, not a fresh form
        for key in ("line1", "landmark", "city", "pincode"):
            held = conversation.proposal.payload.get(key)
            if held and not conversation.draft.get(key):
                conversation.draft[key] = held
        conversation.proposal = None
        decision = replace(decision, intent="address_update")
    elif declined_affirm:
        decision = Decision(intent="unknown", language=decision.language)
    elif (
        not revised
        and conversation.proposal is not None
        and affirmed
        and decision.intent not in {"affirm", "opt_out", "abuse"}
    ):
        decision = replace(decision, intent="affirm")

    pincode_result = None
    if decision.intent == "address_update" and pincode_lookup:
        # the pincode may have been given on an earlier turn
        pincode = decision.pincode or conversation.draft.get("pincode")
        if pincode:
            pincode_result = await pincode_lookup(pincode)

    turn = route_decision(
        conversation,
        decision,
        today=today,
        now=now,
        pincode_result=pincode_result,
    )
    turn = _apply_guard(replace(_enforce_brand(brand, turn), decision=decision))
    if declined_affirm:
        turn = replace(turn, refusal=Codes.CONFIRMATION_MISMATCH)

    # the customer says they do not know a landmark: asking the same question
    # again is a loop (FR-5.4 is the way out)
    if turn.refusal is Codes.ADDRESS_INCOMPLETE and NO_LANDMARK_RE.search(text):
        hand_off(conversation, "address_landmark")
        return _apply_guard(
            replace(
                turn,
                replies=[say("needs_human", conversation.language)],
                needs_human=True,
                status="needs_human",
            )
        )

    # the server decided; now let the model say it in the customer's own words
    if turn.write is not None and turn.write[0] == "opt_out":
        # FR-6.4 the last thing they hear is one sentence, in their language,
        # with no question attached - the template says exactly that
        return _apply_guard(turn)

    secret = proposal_values(conversation)
    turn = await rephrase(turn, conversation, llm=llm, brand=brand, hidden=secret, usage=usage)
    # FR-6.7 ... and the guard runs again on what it wrote
    return _apply_guard(turn)
