"""One customer turn, start to finish.

FR-3.2  the model reads the message and drafts the wording
FR-3.3  `route_decision` decides what actually happens
FR-6.4  a STOP is caught before the model is ever called
FR-6.7  every reply passes the outbound guard before it leaves
"""

from __future__ import annotations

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
    settle_language,
)
from .brands import Brand, config_for
from .llm import LlmClient
from .safety import Codes, guard_outbound, is_stop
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
    address_lookup: Callable[[], Awaitable[dict[str, Any]]] | None = None,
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
    messages = extraction_messages(context, conversation, text, today=today, brand=brand)
    result = await llm.complete(messages, json_mode=True)
    decision = parse_decision(result.text)
    if decision.language:
        # the customer's own words decide the language, not the shipment hint
        conversation.language = settle_language(decision.language, text, conversation.language)

    if decision.intent == "address_query":
        # FR-6.1 the address never goes to the model, so the answer is composed
        # here from the TMS record instead of being written by the model.
        address = await address_lookup() if address_lookup else None
        if address:
            reply = (
                f"The address we have for this parcel is {address.get('line1')}, "
                f"{address.get('city')} {address.get('pincode')}. Is that correct?"
            )
        else:
            reply = (
                "I cannot read the address back here, but I can update it - could you "
                "share the house number, a landmark and the pincode?"
            )
        return _apply_guard(replace(Turn([reply], status="open"), decision=decision))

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
    # the server decided; now let the model say it in the customer's own words
    return await rephrase(turn, conversation, llm=llm, brand=brand)
