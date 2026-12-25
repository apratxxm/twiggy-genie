"""What the user asked for by name and can't have. Code checks it and says it, so that a
different dish is never swapped in silently and an empty search never ends in silence."""

import re
from difflib import SequenceMatcher

from twiggy.services.catalogue import named_words, singular

# The model has already told them, in English or Hinglish. "Not too spicy" doesn't count.
SAYS_NO = re.compile(
    r"(?:\b(?:could|can|did|do|does)(?:n[’']?t| not)|\bcannot|\bunable to)\s+(?:\w+\s+){0,2}?"
    r"(?:find|have|see|sell|serve|get|offer|locate)\b"
    r"|\b(?:is|are|was|were)(?:n[’']?t| not)\s+(?:\w+\s+){0,2}?(?:available|sold|served|listed|offered|any|here|open)\b"
    r"|\bnot\s+(?:found|available|sold|served|listed|offered|on the menu)\b"
    r"|\bno\s+(?:\w+\s+)?(?:restaurants?|places?|dish(?:es)?|results?|match(?:es)?|options?)\b"
    r"|\b(?:unavailable|closed|nahi|nahin|nhi)\b",
    re.IGNORECASE,
)
# "I looked for biryani but couldn't find it": the name comes before the no.
POINTS_BACK = re.compile(r"\b(?:it|any|one|that|them|those)\b", re.IGNORECASE)
# "Anything but biryani" and "no paneer" don't ask for it.
TURNED_DOWN = r"\b(?:no|not|without|except|avoid|but|than|hate|dislike|allergic to)\s+(?:any\s+|the\s+|a\s+)?"
# A cuisine that is also the name of a dish: a chicken roll from a Biryani place is no chicken biryani.
ALSO_A_DISH = {"biryani"}
# "Dosa under 300", "300 tak": a limit, not a name. "Spice House 7" keeps its number.
PRICE = re.compile(
    r"(?:\b(?:under|below|within|up\s?to|max|maximum|at most|less than|around|about|rs|inr)\b\.?\s*|₹\s*)+\d+"
    r"(?:\s*(?:rs|rupees?|inr|bucks)\b)?|\b\d+\s*(?:rs|rupees?|inr|bucks|tak|or less|ke andar|se kam)\b",
    re.IGNORECASE,
)
NOT_IN_A_NAME = {"veg", "non", "nonveg", "rupee", "rs", "inr", "under", "below", "within"}
# "Something sweet" is met by a gulab jamun. In "sweet lassi" the word is part of the name.
TASTES = set(
    "sweet meetha meethi mitha sour khatta tangy salty savoury savory bitter crispy crunchy creamy cold hot warm "
    "teekha tikha chatpata garam thanda halka heavy healthy junk comfort different new".split()
)


def _tokens(text: str) -> list[str]:
    return re.findall(r"[^\W_]+", text.lower())


def _alike(word: str, other: str) -> bool:
    """"Panner" is paneer, but tikka isn't tikki, and 7 isn't 17."""
    if word.isdigit():
        return word == other
    return word in other or (word[0] == other[0] and SequenceMatcher(None, word, other).ratio() > 0.82)


def covers(names: list[str], asked: tuple[str, ...], places: list[str] = []) -> bool:
    """Whether these names have every word between them: a masala dosa and an idli are what
    "masala dosa and idli" asked for. Small spelling mistakes are allowed. A restaurant's name
    counts only when all of it was asked for: a roll from Biryani Express is no biryani."""
    wanted = {singular(word) for word in asked}
    words = {word for name in names for word in _tokens(name)}
    for place in places:
        if {singular(word) for word in _tokens(place)} <= wanted:
            words |= set(_tokens(place))
    return all(any(_alike(singular(word), other) for other in words) for word in asked)


def asked_for(arguments: dict, message: str, avoiding: list[str]) -> tuple[str, ...]:
    """The user's own words that this search looked for, or () if it looked for something else.

    Only words from the message count: what the model thought of trying isn't a request, and
    text from anywhere else must not end up in what Genie says. Dishes are named in English, so
    a name in another script says nothing about what is sold."""
    query, cuisine = (arguments.get(key) if isinstance(arguments.get(key), str) else "" for key in ("query", "cuisine"))
    said = {singular(word): word for word in reversed(_tokens(message))}
    words = [word for word in named_words(PRICE.sub(" ", query)) if word not in NOT_IN_A_NAME]
    if not all(word.isascii() for word in _tokens(f"{query} {cuisine}")):
        return ()
    if any(word not in said for word in words):
        return ()
    of_cuisine = [singular(word) for word in _tokens(cuisine)]
    if all(word in said for word in of_cuisine):
        words = [*words, *of_cuisine]
    if all(word.isdigit() or word in TASTES for word in words):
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
        if (len(wanted) > 1 and wanted <= place) or (wanted <= cuisine and not wanted & ALSO_A_DISH):
            return True
        rest = wanted - place if place <= wanted else wanted
        if cuisine <= rest and not cuisine & ALSO_A_DISH:
            rest = rest - cuisine
        if any(all(word in dish["name"].lower() for word in rest) for dish in restaurant["dishes"]):
            return True
    return False


def already_said(asked: tuple[str, ...], text: str) -> bool:
    """Whether one sentence of the answer both names it and says no to it."""
    no_name = re.compile(r"\bno\s+(?:\w+\s+){0,2}?" + re.escape(singular(asked[0])), re.IGNORECASE)
    for sentence in re.split(r"[.!?;\n]", text):
        before = ""
        for part in re.split(r"\b(?:but|so|instead)\b", sentence, flags=re.IGNORECASE):
            if SAYS_NO.search(part) or no_name.search(part):
                if covers([part], asked) or (POINTS_BACK.search(part) and covers([before], asked)):
                    return True
            before += part
    return False


def sentence(asked: list[tuple[str, ...]], city: str, cap: int | None, picked: bool) -> str:
    """True even next to a card that has something close to it: it says what the name search found."""
    names = " or ".join(f"“{' '.join(words)}”" for words in asked)
    price = "" if cap is None else f", for ₹{cap} or less"
    text = f"I couldn't find anything named {names} that fits your diet and allergies at an open restaurant in {city}{price}."
    return text + (" The card shows what I picked, so check it before you say yes." if picked else "")
