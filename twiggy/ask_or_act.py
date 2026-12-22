"""Two small decisions Genie makes in code, without a model.

Written by hand. Spec: below and docs/GENIE.md, "A turn". Tests: tests/test_ask_or_act.py.
Both take the user's message as typed, in English or Hinglish (Hindi in Latin letters).
Both are pure functions: no database, no network, no model. Ignore case, extra spaces
and punctuation unless the spec says otherwise.
"""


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
    raise NotImplementedError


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
    raise NotImplementedError
