"""What code reads from a message itself, so that the model can't miss it. Pure functions.

Read here: a price cap for the whole order, allergens to avoid, "veg only", and whether
the message only says no. Where unsure, block more rather than less.

Known limits (no model is involved, these are word patterns):
- English and Hinglish in Latin letters. Not Devanagari or other scripts.
- A price needs a cue ("under", "budget", "se kam"): "300 rupees" alone isn't a cap, and
  number words ("three hundred") aren't read. A number under 30 needs a currency sign.
- Foods we can't check ("mushroom") are only picked up in English forms such as
  "no mushroom", "without mushroom" or "allergic to mushroom", one word each.
  "mushroom nahi" is missed.
- "peanuts make me sick" has no cue word and is missed. The profile's allergens always apply.
- "no paneer" blocks all dairy and "no crab" all shellfish. Only the user can lift that.
- "no peanuts, chicken biryani" reads like the list "no milk, chicken", so veg only stays on
  if it was on. "no peanuts. chicken biryani" is clear.
- A dish with "veg" in its name ("veg biryani") turns on veg only until meat is asked for.
"""

import re
from difflib import get_close_matches

# Word -> the names the services understand. Plurals are handled by _lookup.
FOODS: dict[str, tuple[str, ...]] = {}
for _names, _words in (
    (("peanut",), "peanut groundnut mungfali moongfali mungphali moongphali shengdana"),
    (("tree_nut",), "cashew kaju almond badam walnut akhrot pistachio pista hazelnut pecan treenut"),
    (("peanut", "tree_nut"), "nut"),
    (("dairy",), "dairy milk lactose doodh dudh paneer cheese butter ghee curd dahi cream yogurt yoghurt"),
    (("gluten",), "gluten wheat maida atta gehu gehun"),
    (("soy",), "soy soya soybean tofu"),
    (("egg",), "egg anda ande anday"),
    (("shellfish",), "shellfish prawn shrimp crab lobster jhinga"),
    (("fish",), "fish machli machhli"),
    (("fish", "shellfish"), "seafood"),
):
    FOODS.update({word: _names for word in _words.split()})

KNOWN = ("dairy", "gluten", "soy", "peanut", "tree_nut", "egg", "shellfish", "fish")
MAX_ALLERGENS = 20  # what the tools accept in one call

PHRASES = {"tree nut": "treenut", "ground nut": "groundnut", "peanut butter": "peanut", "sea food": "seafood",
           "shell fish": "shellfish", "soya bean": "soybean", "cashew nut": "cashew"}  # fmt: skip

# Words after "no" or "without" that aren't food.
NOT_FOOD = set("""a an the any anything more less other one two extra such that this these those it its
i we you me my is are was be to of for on in at or and but not only just than please pls thanks thank
problem problems issue issues worries worry hurry rush wait waiting idea need matter way longer time
spicy spice spices mild hot sweet oil oily preference preferences restriction restrictions limit budget
delivery fee fees charge charges tax taxes order ordering cancel confirmation minimum maximum cash
allergy allergies allergic thing things nothing sorry yes no veg nonveg non cutlery napkins straw
change changes questions doubt doubts chance good great idk clue""".split())


def _normalise(text: str) -> str:
    text = text.lower().replace("’", "'").replace("-", " ")
    for phrase, word in PHRASES.items():
        text = re.sub(rf"\b{phrase}(s?)\b", rf"{word}\1", text)
    return re.sub(r"[ \t]+", " ", text).strip()


def _lookup(word: str) -> tuple[str, ...]:
    """The allergen names for a word, allowing plurals and small spelling mistakes."""
    for form in (word, word.removesuffix("s"), word.removesuffix("es")):
        if form in FOODS:
            return FOODS[form]
    if len(word) >= 4 and word not in NOT_FOOD:
        close = get_close_matches(word, FOODS, n=1, cutoff=0.8)
        if close:
            return FOODS[close[0]]
    return ()


# "no X", "without X": X may also be a food we can't check.
BEFORE_ANY = (r"\bno\b", r"\bwithout\b", r"\ball?erg(?:ic|y) (?:to|of)\b", r"\bavoid(?:ing)?\b", r"\bbina\b",
              r"\bintolerant (?:to|of)\b", r"\bnothing (?:with|containing)\b")  # fmt: skip
# Softer wordings, only trusted for foods we know.
BEFORE_KNOWN = (r"\b(?:can't|cannot|cant) (?:eat|have|take)\b", r"\b(?:don't|dont|do not|doesn't|does not|shouldn't|should not|must not|mustn't|never|not) "
                r"(?:add|use|put|want|eat|like|take|have|include|contain)\b",
                r"\b(?:skip|hold|remove|exclude|minus|leave out)\b")  # fmt: skip
# "X free", "X nahi": the food comes first.
AFTER = (r"free\b", r"all?erg(?:y|ies|ic)\b", r"intoleran(?:t|ce)\b", r"se all?erg", r"(?:ki|ka) all?erg",
         r"nahi+n?\b", r"mat\b", r"na (?:ho|hon|da+l\w*)\b",
         r"(?:(?:is|are) )?not allowed\b", r"ke bina\b", r"(?:ke )?bagair\b")  # fmt: skip
JOIN = r"(?:\s*(?:,|&|/|\band\b|\bor\b|\baur\b|\bya\b|\bnor\b)\s*|\s+)"


def _listed_after(text: str, start: int, unknown_too: bool, lookup) -> tuple[list[str], int]:
    """The foods listed right after a cue, such as "peanuts, soy and milk". Returns where it ends."""
    found: list[str] = []
    end = start
    filler = re.compile(r"\s*(?:(?:any|the|added|all)\s+)?([a-z_']+)")
    match = filler.match(text, end)
    while match:
        word = match.group(1)
        names = lookup(word)
        if names:
            found += names
        elif not found and unknown_too and word not in NOT_FOOD and len(word) > 2:
            found.append(word.removesuffix("s"))
        else:
            break
        end = match.end()
        join = re.compile(JOIN).match(text, end)
        match = re.compile(r"(?:(?:no|any|the)\s+)?([a-z_']+)").match(text, join.end()) if join else None
    return found, end


def _listed_before(text: str, stop: int, lookup) -> tuple[list[str], int]:
    """The known foods listed right before a cue, such as "peanut aur soy nahi"."""
    found: list[str] = []
    start = stop
    pattern = re.compile(rf"([a-z_]+){JOIN}?$")
    while match := pattern.search(text[:start]):
        names = lookup(match.group(1))
        if not names:
            break
        found += names
        start = match.start()
    return found, start


def _refused(text: str, lookup=_lookup) -> tuple[list[str], list[tuple[int, int]]]:
    """The foods the text says no to, and where it does."""
    found: list[str] = []
    spans = []
    for cues, unknown_too in ((BEFORE_ANY, True), (BEFORE_KNOWN, False)):
        for cue in cues:
            for match in re.finditer(cue, text):
                names, end = _listed_after(text, match.end(), unknown_too, lookup)
                if names:
                    found += names
                    spans.append((match.start(), end))
    for cue in AFTER:
        for match in re.finditer(rf"(?<![a-z]){cue}", text):
            names, start = _listed_before(text, match.start(), lookup)
            if names:
                found += names
                spans.append((start, match.end()))
    if not found and re.search(r"all?erg", text):  # an allergy is mentioned some other way: take every food named
        for match in re.finditer(r"[a-z_]+", text):
            found += _lookup(match.group())
    return found, spans


def _ordered(names: list[str]) -> list[str]:
    """Without repeats, the ones that can be checked first so that they are never cut off."""
    unique = list(dict.fromkeys(name[:40] for name in names))
    return sorted(unique, key=lambda name: name not in KNOWN)[:MAX_ALLERGENS]


def allergens(text: str) -> list[str]:
    return _ordered(_refused(_normalise(text))[0])


def merge(old: list[str], new: list[str]) -> list[str]:
    return _ordered([*old, *new])


NOT_MONEY = (r"(?!\d|[.,]\d)(?!\s*(?:min\b|mins\b|minute|hour|hr|sec|km|kms|star|people|person|pax|log|items?\b|"
             r"dishes|plates?|pieces?|pcs|calor|kcal|cal\b|%|am\b|pm\b|baje|degree|g\b|gm|grams?|ml\b))")  # fmt: skip
MONEY = r"(?P<currency>₹|\brs\b\.?|\binr\b|\brupees?\b)?\s*"
NUMBER = rf"(?P<number>\d+(?:,\d{{3}})*(?:\.\d+)?)(?P<k>k\b)?{NOT_MONEY}"
CURRENCY_AFTER = r"\s*(?P<unit>₹|rs\b\.?|inr\b|rupees?\b|rupaye\b|rupay\b|/\-|bucks\b)?"
# Times, taken out before looking for prices: "30-40 minutes", "10:30 tak", "arriving within 45".
TIMES = (r"\b\d+\s*(?:-|–|to)\s*\d+\s*(?:min|hour|hr)\w*|\b\d{1,2}:\d{2}\b(?:\s*[ap]m\b)?(?:\s*(?:tak|se pehle)\b)?|"
         r"\b(?:arriv|deliver|reach|com|here)\w*\s+(?:in|within|by|before)\s+\d{1,2}\b(?!\s*(?:rs|rupee|₹|k\b)|[,.]?\d)")
MAX_CAP = 1_000_000  # above this it is no limit, and the database column would overflow
CUE_FIRST = (r"\b(?:under|below|within|less than|cheaper than|up ?to|max(?:imum)?(?: of)?|budget(?: is| of| hai)?|"
             r"not? (?:more|above|over)(?: than)?|at most|limit(?: is| of)?|"
             r"(?:don't|dont|do not|shouldn't|should not|can't|cannot|must not|mustn't|not) (?:[a-z]+ ){0,3}?"
             r"(?:more than|over|above|exceed(?:ing)?|cross))\s*[:=]?\s*")  # fmt: skip
CUE_LAST = (r"\s*(?:max(?:imum)?\b|budget\b|or (?:less|under|below)\b|(?:ke|k) (?:andar|ander|under|neeche|niche)\b|"
            r"se (?:kam|neeche|niche|upar nahi|zyada nahi|jyada nahi)\b|tak\b|limit\b)")  # fmt: skip


def price_cap(text: str) -> int | None:
    """The most the user said the whole order may cost, in rupees."""
    text = _normalise(re.sub(TIMES, " ", text.lower()))
    amounts = []
    for pattern in (CUE_FIRST + MONEY + NUMBER + CURRENCY_AFTER, MONEY + NUMBER + CURRENCY_AFTER + CUE_LAST):
        for match in re.finditer(pattern, text):
            digits = match["number"].replace(",", "")
            if len(digits) > 12:
                continue
            number = float(digits) * (1000 if match["k"] else 1)
            if number > MAX_CAP:
                continue
            if number >= 30 or match["currency"] or match["unit"]:
                amounts.append(int(number))
    return min(amounts) if amounts else None


NO_NONVEG = r"\b(?:no|not|nothing|without|(?:don't|dont|do not|never) (?:eat|want|have|take)) (?:any )?nonveg\b"
VEG_STRONG = (r"\b(?:pure veg|veg only|only veg(?:etarian)?|vegetarian|vegan|shakahari|sirf veg|veg hi)\b|"
              rf"{NO_NONVEG}|\bnonveg (?:nahi|mat)\b")  # fmt: skip
VEG_OFF = (r"\bnot (?:a )?vegetarian\b|\bnot (?:pure )?veg\b|\bveg(?: only)? (?:no longer|not needed|is off)\b|"
           r"\b(?:no need for|forget|drop) (?:the )?veg(?: only)?\b|\bnonveg\b|\banything is fine\b")  # fmt: skip
MEAT = (r"\b(?:eggs?|anda|ande|chicken|murgh|murga|mutton|lamb|meat|keema|fish|machli|machhli|prawns?|shrimp|crab|"
        r"lobster|jhinga|seafood|pork|beef|bacon)\b")  # fmt: skip


# "Does it have egg?" asks about a dish. "Can I get chicken biryani?" asks for one.
QUESTION = r"\?|^(?:does|do|is|are|has|kya|which|what|why|how)\b"
REQUEST = (r"(?<!don't )(?<!dont )(?<!do not )\b(?:want|get|order|add|give|can i|could i|i'll|let's|make it|instead|"
           r"chahiye|mangwa\w*|khila\w*)\b")  # fmt: skip


def _food_or_meat(word: str) -> tuple[str, ...]:
    return _lookup(word) or (("meat",) if re.fullmatch(MEAT + r"|nonveg", word) else ())


def veg_only(text: str) -> bool | None:
    """True: veg only from now on. False: it no longer applies. None: nothing said about it."""
    text = _normalise(text)
    text = re.sub(r"\bnon ?veg(?:etarian)?\b", "nonveg", text)
    off = re.search(VEG_OFF.replace(r"|\bnonveg\b", ""), text)
    if off and not re.search(NO_NONVEG, text):
        return False
    if re.search(VEG_STRONG, text):
        return True
    # Meat asked for, not refused: cut out "no chicken", "chicken nahi chahiye" and the like first.
    _, spans = _refused(text, _food_or_meat)
    for start, end in sorted(spans, reverse=True):
        text = text[:start] + " " + text[end:]
    only_asks = re.search(QUESTION, text) and not re.search(REQUEST, text)
    if not only_asks and not re.search(r"all?erg", text) and re.search(MEAT + r"|\bnonveg\b", text):
        return False
    if re.search(r"\bveg(?:gie)?\b", text):
        return True
    return None


DECLINE = {"no", "nope", "nah", "cancel", "stop", "nahi", "nahin", "mat", "dont", "don't", "not", "nevermind",
           "chhodo", "chodo", "rehne"}  # fmt: skip
DECLINE_FILLER = set("""thanks thank you please pls it that this the order karo kar do na abhi ji bhai yaar now
yet place mind never i want to leave de rahne dena karna karein sorry ok okay""".split())


def only_declines(text: str) -> bool:
    """True if the message says no and nothing else."""
    words = re.findall(r"[a-z']+|\d+|[^\s\x00-\x7f]", _normalise(text))
    return bool(words) and set(words) <= DECLINE | DECLINE_FILLER and bool(set(words) & DECLINE)


def mentions_cancel(text: str) -> bool:
    return "cancel" in text.lower()
