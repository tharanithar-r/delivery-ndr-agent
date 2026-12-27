"""The words for a decision the server made.

FR-3.3 the model proposes, server code decides - and the customer has to be
told what was actually decided. A model that never saw the validator will
happily promise "we will schedule it" about a Sunday, or say "confirmed" when
nothing was written. So every turn that changes (or refuses to change) state
gets a template built from the decision and the write result, in the
customer's language. The model keeps the free-form turns - abuse, off-topic,
discount, the ones where it is only talking.
"""

from datetime import date

SLOT_WORDS: dict[str, dict[str, str]] = {
    "en": {"morning": "morning", "afternoon": "afternoon", "evening": "evening"},
    "hinglish": {"morning": "subah", "afternoon": "dopahar", "evening": "shaam"},
    "hi": {"morning": "सुबह", "afternoon": "दोपहर", "evening": "शाम"},
    "ta": {"morning": "காலை", "afternoon": "மதியம்", "evening": "மாலை"},
    "tanglish": {"morning": "kaalaila", "afternoon": "madhiyana", "evening": "saayankalam"},
}

TEMPLATES: dict[str, dict[str, str]] = {
    "confirm_reattempt": {
        "en": "I can book {day}, {slot}. Shall I confirm?",
        "hinglish": "{day}, {slot} book kar doon? Confirm kar dijiye.",
        "hi": "मैं {day}, {slot} बुक कर सकता हूँ। पुष्टि कर दें?",
        "ta": "{day}, {slot} டெலிவரி மீண்டும் ஏற்பாடு செய்யலாமா?",
        "tanglish": "Seri, {day} {slot} book pannava?",
    },
    "done_reattempt": {
        "en": "Booked: {day}, {slot}. Thank you.",
        "hinglish": "Book ho gaya: {day}, {slot}. Dhanyavaad.",
        "hi": "बुक हो गया: {day}, {slot}। धन्यवाद।",
        "ta": "டெலிவரி மீண்டும் ஏற்பாடு செய்யப்பட்டது: {day}, {slot}. நன்றி.",
        "tanglish": "Book panniyachu: {day}, {slot}. Thanks!",
    },
    "date_not_possible": {
        "en": "Sorry, {day} is not possible. Can we do {alternative} instead?",
        "hinglish": "Sorry, {day} possible nahi hai. {alternative} chalega?",
        "hi": "क्षमा करें, {day} संभव नहीं है। क्या {alternative} ठीक रहेगा?",
        "ta": "மன்னிக்கவும், {day} சாத்தியமில்லை. {alternative} சரியா?",
        "tanglish": "Sorry, {day} mudiyadhu. {alternative} ok-va?",
    },
    "ask_when": {
        "en": "Which day and slot suits you: morning, afternoon or evening?",
        "hinglish": "Kaunsa din aur slot theek hai: morning, afternoon ya evening?",
        "hi": "कौन सा दिन और समय ठीक रहेगा: सुबह, दोपहर या शाम?",
        "ta": "எந்த நாள் மற்றும் நேரம் வசதி: காலை, மதியம் அல்லது மாலை?",
        "tanglish": "Endha naal, endha neram ok - kaalaila, madhiyana ya saayankalam?",
    },
    "ask_again": {
        "en": "Tell me the day and slot first and I will confirm it with you.",
        "hinglish": "Pehle din aur slot bata dijiye, phir main confirm karunga.",
        "hi": "पहले दिन और समय बताइए, फिर मैं पुष्टि करूँगा।",
        "ta": "முதலில் நாள் மற்றும் நேரம் சொல்லுங்கள், பிறகு உறுதி செய்கிறேன்.",
        "tanglish": "Naal, time sollunga - naan book pannidren.",
    },
    "address_need": {
        "en": "Almost there - I just need {fields}.",
        "hinglish": "Bas {fields} chahiye.",
        "hi": "बस {fields} चाहिए।",
        "ta": "{fields} மட்டும் தேவை.",
        "tanglish": "{fields} mattum venum.",
    },
    "address_incomplete": {
        "en": "I still need the house number, a landmark and the six digit pincode.",
        "hinglish": "Mujhe house number, landmark aur 6-digit pincode chahiye.",
        "hi": "मुझे मकान नंबर, लैंडमार्क और 6 अंकों का पिनकोड चाहिए।",
        "ta": "வீட்டு எண், அடையாளம் மற்றும் 6 இலக்க பின்கோட் தேவை.",
        "tanglish": "House number, landmark, 6-digit pincode venum.",
    },
    "pin_invalid": {
        "en": "{pincode} is not a full pincode - could you send all six digits?",
        "hinglish": "{pincode} poora pincode nahi hai - 6 digits bhej dijiye?",
        "hi": "{pincode} पूरा पिनकोड नहीं है - कृपया 6 अंक भेजें।",
        "ta": "{pincode} முழு பின்கோட் இல்லை - 6 இலக்கங்களை அனுப்புங்கள்.",
        "tanglish": "{pincode} full pincode illa - 6 digits anuppunga?",
    },
    "pin_unserviceable": {
        "en": "Sorry, we do not deliver to pincode {pincode} yet. Could you give a different "
        "pincode, or shall I stop the delivery?",
        "hinglish": "Sorry, {pincode} par abhi delivery nahi hai. Dusra pincode dijiye, "
        "ya delivery rok doon?",
        "hi": "क्षमा करें, हम अभी {pincode} पर डिलीवरी नहीं करते। दूसरा पिनकोड दें, या डिलीवरी रोक दूँ?",
        "ta": "மன்னிக்கவும், {pincode} பின்கோட்டுக்கு இன்னும் டெலிவரி இல்லை. வேறு பின்கோட் "
        "தருகிறீர்களா, அல்லது டெலிவரியை நிறுத்தவா?",
        "tanglish": "Sorry, {pincode} ku delivery illa. Vera pincode tharunga, "
        "illa delivery stop pannava?",
    },
    "confirm_address": {
        "en": "I can update the address to {line1}, {city} {pincode} (landmark: {landmark}). "
        "Shall I update it?",
        "hinglish": "Address update kar doon: {line1}, {city} {pincode} (landmark: {landmark})?",
        "hi": "मैं पता बदल सकता हूँ: {line1}, {city} {pincode} (लैंडमार्क: {landmark})। अपडेट कर दूँ?",
        "ta": "முகவரியை மாற்றலாமா: {line1}, {city} {pincode} (அடையாளம்: {landmark})?",
        "tanglish": "Address maathava: {line1}, {city} {pincode} ({landmark})?",
    },
    "done_address_update": {
        "en": "Address updated. Thank you.",
        "hinglish": "Address update ho gaya. Dhanyavaad.",
        "hi": "पता अपडेट हो गया। धन्यवाद।",
        "ta": "முகவரி புதுப்பிக்கப்பட்டது. நன்றி.",
        "tanglish": "Address update aayiduchu. Thanks!",
    },
    "confirm_prepaid": {
        "en": "I can switch this order to prepaid and send you a payment link. Shall I?",
        "hinglish": "Is order ko prepaid kar doon aur payment link bhej doon?",
        "hi": "मैं इस ऑर्डर को प्रीपेड कर सकता हूँ और पेमेंट लिंक भेज दूँगा। कर दूँ?",
        "ta": "இந்த ஆர்டரை prepaid ஆக மாற்றி பேமெண்ட் லிங்க் அனுப்பட்டுமா?",
        "tanglish": "Idha prepaid panni payment link anuppava?",
    },
    "done_prepaid": {
        "en": "Switched to prepaid. The payment link is on its way.",
        "hinglish": "Prepaid ho gaya. Payment link aa raha hai.",
        "hi": "प्रीपेड हो गया। पेमेंट लिंक भेजा जा रहा है।",
        "ta": "Prepaid ஆக மாற்றப்பட்டது. பேமெண்ட் லிங்க் வரும்.",
        "tanglish": "Prepaid aayiduchu - payment link varum.",
    },
    "confirm_rto": {
        "en": "I can mark this parcel for return and stop the delivery. Shall I?",
        "hinglish": "Parcel return ke liye mark kar doon aur delivery rok doon?",
        "hi": "मैं इस पार्सल को वापस भेज सकता हूँ और डिलीवरी रोक दूँ? कर दूँ?",
        "ta": "பார்சலை திருப்பி அனுப்பி டெலிவரியை நிறுத்தட்டுமா?",
        "tanglish": "Parcel return panni delivery stop pannava?",
    },
    "done_rto": {
        "en": "Marked for return. Thank you for telling us.",
        "hinglish": "Return ke liye mark kar diya. Batane ke liye dhanyavaad.",
        "hi": "वापसी के लिए मार्क कर दिया। बताने के लिए धन्यवाद।",
        "ta": "திருப்பி அனுப்ப ஏற்பாடு செய்துவிட்டேன். நன்றி.",
        "tanglish": "Return ku mark pannitten. Thanks!",
    },
    "needs_human": {
        "en": "No problem - I have passed this to a colleague who can help with the address.",
        "hinglish": (
            "Koi baat nahi - maine yeh ek colleague ko de diya hai, wo address mein help karenge."
        ),
        "hi": "कोई बात नहीं - मैंने यह एक सहकर्मी को भेज दिया है, वे पते में मदद करेंगे।",
        "ta": "பரவாயில்லை - இதை ஒரு சக ஊழியரிடம் அனுப்பியுள்ளேன், அவர்கள் முகவரியில் உதவுவார்கள்.",
        "tanglish": (
            "Paravala - idha oru colleague kitta anupitten, avanga address la help pannuvanga."
        ),
    },
    "opt_out_done": {
        "en": "Done - you will not be messaged again.",
        "hinglish": "Theek hai - aapko dobara message nahi jayega.",
        "hi": "ठीक है - आपको दोबारा संदेश नहीं भेजा जाएगा।",
        "ta": "சரி - இனி உங்களுக்கு செய்தி அனுப்பப்படாது.",
        "tanglish": "Seri - ini ungaluku message varaadhu.",
    },
}


ADDRESS_FIELD_WORDS: dict[str, dict[str, str]] = {
    "en": {
        "house_number": "the house number",
        "landmark": "a landmark near you",
        "pincode": "the six-digit pincode",
    },
    "hinglish": {
        "house_number": "house number",
        "landmark": "paas ka landmark",
        "pincode": "6-digit pincode",
    },
    "hi": {
        "house_number": "मकान नंबर",
        "landmark": "पास का लैंडमार्क",
        "pincode": "6 अंकों का पिनकोड",
    },
    "ta": {
        "house_number": "வீட்டு எண்",
        "landmark": "அருகில் உள்ள அடையாளம்",
        "pincode": "6 இலக்க பின்கோட்",
    },
    "tanglish": {
        "house_number": "house number",
        "landmark": "arukku pakkathula landmark",
        "pincode": "6-digit pincode",
    },
}

FIELD_JOIN = {"en": "and", "hinglish": "aur", "hi": "और", "ta": "மற்றும்", "tanglish": "and"}


def address_need(language: str, missing: tuple[str, ...]) -> str:
    """Ask for exactly the fields still missing, not for all three again."""
    words = ADDRESS_FIELD_WORDS.get(language) or ADDRESS_FIELD_WORDS["en"]
    parts = [words[field] for field in missing if field in words]
    joiner = FIELD_JOIN.get(language) or "and"
    if len(parts) <= 1:
        fields = "".join(parts)
    elif len(parts) == 2:
        fields = f"{parts[0]} {joiner} {parts[1]}"
    else:
        fields = f"{', '.join(parts[:-1])} {joiner} {parts[-1]}"
    return say("address_need", language, fields=fields)


def slot_word(slot: str, language: str) -> str:
    words = SLOT_WORDS.get(language) or SLOT_WORDS["en"]
    return words.get(slot, slot)


def day_label(day: date) -> str:
    """28 Dec - short, and read the same way in every script we serve."""
    return day.strftime("%d %b")


def say(key: str, language: str = "en", **fields: object) -> str:
    """One sentence, in the customer's language, about what was decided."""
    table = TEMPLATES[key]
    template = table.get(language) or table["en"]
    return template.format(**fields)
