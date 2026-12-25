"""Ask or act: the cases plain code can decide before the model sees the message.

* Nothing to go on ("something nice", "make it two" with an empty cart): the turn must ask one question,
  and cart tools are switched off so the model cannot guess an order.
* One question was already asked: do not ask another, act on a stated assumption.
* Allergens named in chat ("no peanuts") apply to every later tool call in the conversation, whether or
  not the model remembers to pass them.
"""

import re

from app.domain.guardrails import ALLERGEN_SYNONYMS, normalise_allergens

CART_TOOLS = {"add_to_cart", "update_cart_item", "preview_order", "place_order"}

_VAGUE_WORDS = """
    a an the some any i im am me we us you can could would will want wanna need like get give order
    bring send find show suggest recommend something anything whatever nice good great tasty yummy
    delicious best food eat eating meal hungry starving please pls hi hello hey genie to for of is it
    and just now today tonight have feeling surprise dish dishes stuff help with what do kuch bhi accha
    acha achha khana khane khilao bhook bhookh lagi hai mujhe chahiye de dedo mangwao batao yaar bhai
    namaste ho raha rahi ko ka
"""
_VAGUE = set(_VAGUE_WORDS.split())
_EXISTING_ORDER = re.compile(r"\b(the|last|previous) orders?\b")
_REFERENCE = re.compile(
    r"^\W*(ok |okay |please |and |actually )*("
    r"make (it|that|them) \w+|(double|repeat|remove|change|swap|replace) (it|that|this|them)\b.*|"
    r"(one|two|three|\d+) more|(another|same) (one|again)|the same|same again|add (one|two|\d+) more|"
    r"(isko|ise|usko) .*|(do|teen|ek) kar do)\W*$",
    re.IGNORECASE,
)

# "no paneer" is usually taste, "allergic to paneer" is dairy: food words count only as allergies.
_FOOD_WORDS = {
    "paneer",
    "cheese",
    "butter",
    "ghee",
    "cream",
    "curd",
    "dahi",
    "maida",
    "atta",
    "crab",
    "lobster",
}
_TERMS = sorted((t.replace("_", " ") for t in ALLERGEN_SYNONYMS), key=len, reverse=True)
_TERM = "(" + "|".join(re.escape(t) for t in _TERMS) + ")"
_LIST = (
    rf"{_TERM}(?:\s*(?:,|and|or|&|/|aur|ya)\s*(?:no\s+)?{_TERM})?(?:\s*(?:,|and|or|&|/|aur|ya)\s*{_TERM})?"
)
_ALLERGY = [
    re.compile(rf"\b(?:allergic to|allergy to|intolerant to)\s+{_LIST}\b", re.IGNORECASE),
    re.compile(
        rf"\b{_TERM}\s+(?:se\s+|ki\s+)?(?:mujhe\s+)?(?:allergy|allergic|intoleran\w+)\b", re.IGNORECASE
    ),
]
_AVOID = [
    re.compile(rf"\b(?:no|without|avoid|skip|minus|bina)\s+(?:any\s+)?{_LIST}\b", re.IGNORECASE),
    re.compile(rf"\b{_TERM}[\s-]*free\b", re.IGNORECASE),
    re.compile(rf"\b{_TERM}\s+(?:nahi|nahin|mat|ke bina)\b", re.IGNORECASE),
]
_RELEASE = re.compile(
    rf"\b(?<!no )(?<!without ){_TERM}\s+(?:is|are)\s+(?:actually\s+)?(?:fine|ok|okay|allowed)\b",
    re.IGNORECASE,
)


# Hindi voice input arrives in Devanagari. These words matter for safety, so code maps them to the romanised
# forms the patterns above know. The model reads the original text.
_DEVANAGARI = {
    "मूंगफली": "mungfali", "मूँगफली": "mungfali", "मुंगफली": "mungfali", "दूध": "doodh", "दही": "dahi",
    "पनीर": "paneer", "घी": "ghee", "मक्खन": "butter", "मैदा": "maida", "आटा": "atta", "आटे": "atta",
    "गेहूं": "wheat", "गेहूँ": "wheat", "सोया": "soya", "अंडा": "anda", "अंडे": "anda", "अण्डा": "anda",
    "काजू": "kaju", "बादाम": "badam", "अखरोट": "walnut", "पिस्ता": "pistachio", "मेवा": "nuts", "मेवे": "nuts",
    "नट्स": "nuts", "झींगा": "jhinga", "झींगे": "jhinga", "केकड़ा": "crab", "ग्लूटेन": "gluten", "डेयरी": "dairy",
    "नहीं": "nahi", "नही": "nahi", "मत": "mat", "बिना": "bina", "से": "se", "और": "aur", "या": "ya",
    "एलर्जी": "allergy", "ऐलर्जी": "allergy", "के": "ke", "की": "ki", "है": "hai",
}  # fmt: skip


def _romanise(text: str) -> str:
    return re.sub(r"[\u0900-\u0963]+", lambda m: _DEVANAGARI.get(m.group(), m.group()), text)


def is_too_vague(text: str) -> bool:
    text = text.lower().replace("'", "")
    if _EXISTING_ORDER.search(text):
        return False
    words = re.findall(r"[^\W\d_]+|\d+", text)
    return not words or all(w in _VAGUE for w in words)


def is_dangling_reference(text: str) -> bool:
    return bool(_REFERENCE.match(text.strip()))


# Words that only occur in Hinglish. Words that are also English ("do", "main", "the") are left out.
_HINGLISH_WORDS = """
    hai hain mujhe chahiye kuch bhai yaar kar karo kardo mangwa mangwao mangwana khana khane khani khilao
    khaunga khaungi teekha tikha meetha halka accha acha achha nahi nahin haan haanji theek thik aur wala wali
    ke ki ka ko se mein tak andar bina ek teen chaar paanch batao dedo dijiye rehne mann bhookh isko usko
"""
_HINGLISH = set(_HINGLISH_WORDS.split())


def reply_language(text: str) -> str | None:
    """Say which language to answer in when code can tell.

    Left to itself, the model sometimes answered Hinglish in Tamil to a user in Chennai, or in Bengali.
    """
    if re.search(r"[\u0900-\u097F]", text):
        return "The user wrote in Hindi. Reply in Hindi, in Devanagari."
    if set(re.findall(r"[a-z]+", text.lower())) & _HINGLISH:
        return "The user wrote in Hinglish. Reply in Hinglish: Hindi in Latin letters, no other language."
    return None


def allergens_named(text: str) -> tuple[list[str], list[str]]:
    """Allergens the message asks to avoid, and those it says are fine after all."""
    text = _romanise(text)
    avoid: list[str] = []
    for patterns, food_words_count in ((_ALLERGY, True), (_AVOID, False)):
        for pattern in patterns:
            for m in pattern.finditer(text):
                avoid += [g for g in m.groups() if g and (food_words_count or g.lower() not in _FOOD_WORDS)]
    release = [m.group(1) for m in _RELEASE.finditer(text)]
    return normalise_allergens(avoid), normalise_allergens(release)


def clarify_directive(text: str, *, first_turn: bool, cart_empty: bool, already_asked: bool) -> str | None:
    """A directive when the turn must ask instead of act, else None."""
    if already_asked:
        return None
    if cart_empty and first_turn and is_dangling_reference(text):
        return (
            "The user refers to something, but the cart is empty and nothing was discussed. "
            "Ask one short question: what would they like? Do not assume a dish."
        )
    if cart_empty and is_too_vague(text):
        return (
            "The request gives no dish, cuisine, taste or budget. Ask exactly one short question that offers "
            "two or three concrete directions that fit their diet. Do not add anything to the cart."
        )
    return None
