"""What the user asked for by name and can't have. Code checks it and says it, so that a
different dish is never swapped in silently and an empty search never ends in silence."""

import re
from difflib import SequenceMatcher

from twiggy.services.catalogue import named_words, singular

# The model has already told them, in English or Hinglish. "Not too spicy" doesn't count.
SAYS_NO = re.compile(
    r"(?:\b(?:could|can|did|do|does)(?:n[’']?t| not)|\bcannot|\bunable to)\s+(?:\w+\s+){0,2}?"
    r"(?:find|have|see|sell|serve|get|offer|locate)\b"
    r"|\b(?:is|are|was|were)(?:n[’']?t| not)\s+(?:\w+\s+){0,2}?(?:available|sold|served|listed|offered|any|here|open|on the menu)\b"
    r"|\bnot\s+(?:found|available|sold|served|listed|offered|on the menu)\b"
    r"|\bno\s+(?:\w+\s+)?(?:restaurants?|places?|dish(?:es)?|results?|match(?:es)?|options?)\b"
    r"|\b(?:unavailable|closed|nahi|nahin|nhi)\b",
    re.IGNORECASE,
)
# "I looked for biryani but couldn't find it": the name comes before the no.
POINTS_BACK = re.compile(
    r"\b(?:it|one|that|them|those)\b|\bany\b(?=\s*(?:$|here|in|at|near|open))|^\s*(?:is|are|was|were|not|unavailable|nahi|nahin|nhi)",
    re.IGNORECASE,
)
# "Anything but biryani" and "no paneer" don't ask for it.
TURNED_DOWN = r"\b(?:no|not|without|except|avoid|but|than|hate|dislike|allergic to|had|ate)\s+(?:any\s+|the\s+|a\s+)?"
# "Biryani nahi chahiye".
TURNED_DOWN_AFTER = r"\w*\s+(?:nahi|nahin|nhi|mat)\s+(?:chahiye|chahie|khana|khani|bhejna|do|dena)\b"
# A cuisine that is also the name of a dish: a chicken roll from a Biryani place is no chicken biryani.
ALSO_A_DISH = {"biryani"}
# "Dosa under 300", "300 tak": a limit, not a name. "Spice House 7" keeps its number.
PRICE = re.compile(
    r"(?:\b(?:under|below|within|up\s?to|max|maximum|at most|less than|around|about|rs|inr)\b\.?\s*|₹\s*)+\d+"
    r"(?:\s*(?:rs|rupees?|inr|bucks)\b)?|\b\d+\s*(?:rs|rupees?|inr|bucks|tak|or less|ke andar|se kam)\b",
    re.IGNORECASE,
)
# Nor are these: words for the taste, the occasion or the place. A gulab jamun is "something sweet".
NOT_IN_A_NAME = set(
    "veg non nonveg rupee rs inr under below within ya aur ke ka ki se wala wali wale well rated top place restaurant soon "
    "high low protein healthy family friend friends kids party office guest guests mom dad home ghar birthday date night evening morning "
    "sweet meetha meethi mitha sour khatta tangy salty savoury savory bitter crispy crunchy creamy cold hot warm "
    "teekha tikha chatpata garam thanda halka heavy junk comfort different new".split()
)


# Too far apart for the spelling check.
SPELLINGS = {"idly": "idli", "wada": "vada", "vadai": "vada", "dosai": "dosa", "panir": "paneer"}


def _tokens(text: str) -> list[str]:
    return re.findall(r"[^\W_]+", text.lower())


def _plain(word: str) -> str:
    return SPELLINGS.get(singular(word), singular(word))


def _alike(word: str, other: str) -> bool:
    """Whether two whole words are the same: "panner" is paneer and "choco" is chocolate, but tikka isn't
    tikki, 7 isn't 17, and "fries" aren't fried rice."""
    if _plain(word) == _plain(other):
        return True
    if word.isdigit() or other.isdigit() or word[0] != other[0]:
        return False
    return (len(word) >= 4 and other.startswith(word)) or SequenceMatcher(None, word, other).ratio() > 0.82


def covers(names: list[str], asked: tuple[str, ...], places: list[str] = [], *, either: bool = False) -> bool:
    """Whether these names have every word between them (or any word, for "idli or dosa"): a masala dosa
    and an idli are what "masala dosa and idli" asked for. A restaurant's name counts only when all of
    it was asked for: a roll from Biryani Express is no biryani.

    Known limit: a chicken curry next to a veg biryani counts as "chicken biryani"."""
    wanted = {singular(word) for word in asked}
    words = set()
    for name in names:
        parts = _tokens(name)
        words.update(parts, map("".join, zip(parts, parts[1:], strict=False)))  # "vadapav"
    for place in places:
        if {singular(word) for word in _tokens(place)} <= wanted:
            words.update(_tokens(place))
    return (any if either else all)(any(_alike(word, other) for other in words) for word in asked)


def either_will_do(asked: tuple[str, ...], message: str) -> bool:
    """"Idli ya dosa": one of them is enough."""
    one = "|".join(map(re.escape, asked))
    return bool(re.search(rf"\b(?:{one})\w*\s*(?:\b(?:or|ya)\b|/)\s*(?:\w+\s+){{0,2}}?(?:{one})", message, re.IGNORECASE))


def to_search(asked: tuple[str, ...]) -> str:
    return " ".join(SPELLINGS.get(word, word) for word in asked)


def asked_for(arguments: dict, message: str, avoiding: list[str]) -> tuple[str, ...]:
    """What the user named that this search looked for, or () if it looked for something else.

    Only words from the message count: what the model thought of adding isn't a request, and
    text from anywhere else must not end up in what Genie says. A spelling the model corrected is
    kept corrected. Dishes are named in English, so a name in another script says nothing about what
    is sold."""
    query, cuisine = (arguments.get(key) if isinstance(arguments.get(key), str) else "" for key in ("query", "cuisine"))
    if not all(word.isascii() for word in _tokens(f"{query} {cuisine}")):
        return ()
    said = list(dict.fromkeys(_tokens(message)))
    named = named_words(PRICE.sub(" ", query))
    of_cuisine = [singular(word) for word in _tokens(cuisine)]
    if all(any(singular(word) == other for word in said) for other in of_cuisine):
        named += of_cuisine
    found: dict[int, str] = {}  # where they said it -> the word to use
    for word in named:
        for at, original in enumerate(said):
            if singular(original) == word:
                found[at] = original
                break
        else:
            close = next((at for at, original in enumerate(said) if len(original) > 3 and _alike(original, word)), None)
            if close is not None:
                found.setdefault(close, word)
    ignored = NOT_IN_A_NAME | {singular(word) for name in avoiding for word in _tokens(name)}
    found = {at: word for at, word in found.items() if not {word, singular(word)} & ignored}
    if all(word.isdigit() for word in found.values()):
        return ()
    for at in found:
        original = re.escape(said[at])
        if re.search(rf"{TURNED_DOWN}{original}\b|\b{original}{TURNED_DOWN_AFTER}", message, re.IGNORECASE):
            return ()
    return tuple(found[at] for at in sorted(found))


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
        left = tuple(word for word in asked if singular(word) in rest)
        if any(covers([dish["name"]], left) for dish in restaurant["dishes"]):
            return True
    return False


def already_said(asked: tuple[str, ...], text: str) -> bool:
    """Whether one sentence of the answer both names it and says no to it."""
    no_name = re.compile(r"\bno\s+(?:\w+\s+){0,2}?" + re.escape(singular(asked[0])), re.IGNORECASE)
    for sentence in re.split(r"[.!?;\n]", text):
        before = ""
        for part in re.split(r",|\b(?:but|so|instead)\b", sentence, flags=re.IGNORECASE):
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
