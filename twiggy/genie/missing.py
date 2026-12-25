"""What the user asked for by name and can't have. Code checks it and says it, so that a
different dish is never swapped in silently and an empty search never ends in silence."""

import re

from twiggy.services.catalogue import named_words, singular

# The model has already told them, in English or Hinglish. Only looked for next to the same words.
SAYS_NO = re.compile(
    r"n[’']t\b|\b(?:no|not|none|nothing|cannot|unable|unavailable|sorry|unfortunately|closed|nahi|nahin|nhi)\b",
    re.IGNORECASE,
)
# "Anything but biryani" and "no paneer" don't ask for it.
TURNED_DOWN = r"\b(?:no|not|without|except|avoid|but|than|hate|dislike|allergic to)\s+(?:any\s+|the\s+|a\s+)?"
# A cuisine that is also the name of a dish: a chicken roll from a Biryani place is no chicken biryani.
ALSO_A_DISH = {"biryani"}


def _tokens(text: str) -> list[str]:
    return re.findall(r"[^\W_]+", text.lower())


def asked_for(arguments: dict, message: str, avoiding: list[str]) -> tuple[str, ...]:
    """The user's own words that this search looked for, or () if it looked for something else.

    Only words from the message count: what the model thought of trying isn't a request, and
    text from anywhere else must not end up in what Genie says."""
    query, cuisine = (arguments.get(key) if isinstance(arguments.get(key), str) else "" for key in ("query", "cuisine"))
    said = {singular(word): word for word in reversed(_tokens(message))}
    words = named_words(query)
    if any(word not in said for word in words):
        return ()
    of_cuisine = [singular(word) for word in _tokens(cuisine)]
    if all(word in said for word in of_cuisine):
        words = [*words, *of_cuisine]
    if not words or all(word.isdigit() for word in words):
        return ()
    if set(words) <= {singular(word) for name in avoiding for word in _tokens(name)}:
        return ()
    if any(re.search(TURNED_DOWN + re.escape(said[word]) + r"\b", message, re.IGNORECASE) for word in words):
        return ()
    return tuple(original for word, original in reversed(said.items()) if word in words)


def is_sold(asked: tuple[str, ...], found: dict) -> bool:
    """Whether these search results have it: a dish of that name, or a restaurant or cuisine.
    One word is never a restaurant: "biryani" is a dish, though Biryani Express has it in its name.
    "Masala dosa from Dosa House 41" is the dish and the restaurant together."""
    wanted = {singular(word) for word in asked}
    for restaurant in found["restaurants"]:
        place = {singular(word) for word in _tokens(restaurant["name"])}
        cuisine = {singular(word) for word in _tokens(restaurant["cuisine"])}
        if (len(wanted) > 1 and wanted <= place) or wanted <= cuisine:
            return True
        rest = wanted - place if place <= wanted else wanted
        if cuisine <= rest and not cuisine & ALSO_A_DISH:
            rest = rest - cuisine
        if any(all(word in dish["name"].lower() for word in rest) for dish in restaurant["dishes"]):
            return True
    return False


def already_said(asked: tuple[str, ...], text: str) -> bool:
    text = text.lower()
    return bool(SAYS_NO.search(text)) and all(singular(word) in text for word in asked)


def sentence(asked: list[tuple[str, ...]], city: str, cap: int | None, picked: bool) -> str:
    names = " or ".join(f"“{' '.join(words)}”" for words in asked)
    price = "" if cap is None else f", for ₹{cap} or less"
    text = f"I couldn't find {names} that fits your diet and allergies at an open restaurant in {city}{price}."
    return text + (" I picked something else, so check the card before you say yes." if picked else "")
