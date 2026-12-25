"""Two small decisions Genie makes in code, without a model.

Spec: below and docs/GENIE.md, "A turn". Tests: tests/test_ask_or_act.py.
Both take the user's message as typed, in English or Hinglish (Hindi in Latin letters).
Both are pure functions: no database, no network, no model. Ignore case, extra spaces
and punctuation unless the spec says otherwise.
"""

import re

# Words that don't say what to eat. A message made only of these is worth a question.
# Any other word may be a dish we don't know, so Genie acts on it: a wrong guess costs one "no".
SAYS_NOTHING = frozenset(
    """
    hi hello hey hii namaste please pls thanks thank bhai yaar ji ok okay yes no
    i im am m ll d me my mine we us you your u to for of a an the some any and or so just now
    want wanna need would like could can get give bring send have find show order buy eat feel feeling
    hungry starving food foods khana meal dish dishes item items something anything everything whatever
    nice good great tasty yummy delicious best favourite favorite surprise suggest recommend what should feed there
    it that this these those one ones two three four five more another again same make add extra
    mujhe mere hum humein kuch bhi kuchh koi accha acha achha chahiye chaiye do de dena dedo mangwa mangao
    khilao khilado bhook bhookh lagi lag rahi hai hu hoon ek aur wahi woh wo vo yeh ye phir se
    """.split()
)

YES = frozenset(
    {
        "yes", "yeah", "yep", "yup", "sure", "ok", "okay", "confirm", "confirmed", "go ahead", "do it", "place it",
        "place the order", "order it", "sounds good", "looks good", "haan", "han", "ha", "haanji", "haan ji",
        "ji haan", "theek hai", "thik hai", "chalega", "kar do", "order kar do", "mangwa do", "bilkul", "pakka",
    }
)  # fmt: skip
POLITE = frozenset({"please", "pls", "thanks", "bhai", "yaar", "ji"})


def should_ask(message: str, has_context: bool) -> bool:
    """True if Genie should ask one question instead of acting.

    `has_context` is True when there is something to refer to: a cart with dishes in it,
    or an earlier turn of this conversation that showed food.

    The message is enough to act on (return False) if it names at least one of:
    - a dish or a kind of food: "biryani", "dosa", "a dessert", "lunch food like idli"
    - a cuisine: "chinese", "south indian", "street food", "seafood"
    - a taste: "spicy", "sweet", "light", "tikha", "meetha"
    - a price: "under 300", "300 ke andar", "something cheap"
    - a time: "in 30 minutes", "jaldi", "quick"
    - a diet: "veg", "jain", "vegan", "non veg", "gluten free", "without dairy"
    - a restaurant name: "order from Spice House 7"
    - a meal: "breakfast", "lunch", "dinner", "snack", "khana" with any of the above
    It is also enough if it asks about an order or the cart ("where is my order?",
    "cancel it", "what's in my cart", "did it go through?") or asks for the usual.

    It is not enough if it only refers to something ("make it two", "same again", "that one",
    "add one more") or says nothing about the food ("something nice", "hi", "I am hungry",
    "order food", "kuch bhi"). Then: ask when has_context is False, act when it is True
    (the model can see what "it" means).

    A message that has one of the things above returns False whatever has_context is.
    """
    if has_context:
        return False
    text = _plain(message)
    if re.search(r"(?<!make )(?<!place )(?<!order )\bmy orders?\b", text):  # "show my order" is about an order, "order food" isn't
        return False
    if re.search("[\U0001f32d-\U0001f37f\U0001f950-\U0001f96f]", text):  # an emoji of food or drink
        return False
    words = re.findall(r"\w+", text)
    return all(word in SAYS_NOTHING or word.isdigit() for word in words)


def is_clear_yes(message: str) -> bool:
    """True only if the whole message is a plain yes to the card just shown. When unsure, False.

    A wrong True orders food and can't be taken back. A wrong False only means the user
    is shown the card again, or taps the button.

    Yes words: yes, yeah, yep, yup, sure, ok, okay, confirm, confirmed, "go ahead",
    "do it", "place it", "place the order", "order it", "sounds good", "looks good",
    haan, han, ha, haanji, "haan ji", "ji haan", theek hai, thik hai, chalega,
    "kar do", "order kar do", "mangwa do", bilkul, pakka.
    They may be combined, and may carry polite filler: please, pls, thanks, bhai, yaar, ji.
    ("yes please", "haan kar do", "ok place it, thanks")

    Never a clear yes:
    - anything that adds a condition or a change: "yes but no peanuts", "yes and add a coke",
      "yes, make it two", "ok but make it under 300", "haan lekin tikha kam"
    - a question, even a short one: "yes?", "ok to order?", "haan?"
    - a delay or a doubt: "not yet", "wait", "maybe", "I think so", "ek minute", "baad mein"
    - a negation anywhere: "no", "don't", "nahi", "mat", "ok no", "yes... actually no"
    - anything else in the message: "yes I am vegetarian", "sure, what else is there"
    - an empty message
    """
    text = _plain(message)
    if not re.fullmatch(r"[a-z\s.,!'-]+", text):  # a question mark, a number, an emoji, another script
        return False
    words = re.findall(r"[a-z]+", text)
    if words.count("ha") > 1:  # "ha ha" is a laugh
        return False
    said_yes = False
    while words:
        size = next((n for n in (3, 2, 1) if " ".join(words[:n]) in YES), 0)
        if size:
            said_yes = True
        elif words[0] in POLITE:
            size = 1
        else:
            return False
        words = words[size:]
    return said_yes


def _plain(message: str) -> str:
    return message.lower().replace("\u2019", "'").strip()
