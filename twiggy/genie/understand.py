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
- Only the wordings below are known. "Peanuts make me sick", "peanuts are bad for me" and "I hate
  peanuts" are missed, and so is "only 300 rupees". This is one of two nets: the model is told to
  pass allergies to the tools itself, and can only add to these. The profile's always apply.
- "no paneer" blocks all dairy and "no crab" all shellfish. Only the user can lift that.
- Hinglish that says no before the food ("mat daalo kaju", "nahi chahiye paneer") is missed.
- Foods named after a refusal count as refused unless they start a dish ("no onion, paneer tikka").
  So "I don't want rice, paneer and dal", which could mean either, blocks dairy.
- A list also ends at a few ordinary words: in "no oil or butter", "no spicy peanuts" and "sesame and other
  nuts" the second food is missed.
- "no extra cheese" isn't read as "no cheese".
- "no peanuts, chicken biryani" reads like the list "no milk, chicken", so veg only stays on
  if it was on. "no peanuts. chicken biryani" is clear.
- A dish with "veg" in its name ("veg biryani") turns on veg only until meat is asked for.
"""

import re
from difflib import get_close_matches
from functools import lru_cache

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
change changes questions doubt doubts chance good great idk clue yet now today tomorrow long sure
plate plates enough want get give send add make
from because since as so during while when with under below within right tonight anywhere inside due if ke ever be
what how can could show find suggest help bring let instead rather thank ok okay bhai yaar kuch""".split())
# Ordinary words that the spelling check would take for a food ("what" for wheat, "better" for butter).
NOT_TYPO = set("what better heat bitter batter finish andar bande bada butterfly pasta".split())


def _normalise(text: str) -> str:
    text = text.lower().replace("’", "'").replace("-", " ")
    text = re.sub(r"\begg ?less\b", "egg free", re.sub(r"\bco?eliac\b", "gluten free", text))
    for phrase, word in PHRASES.items():
        text = re.sub(rf"\b{phrase}(s?)\b", rf"{word}\1", text)
    return re.sub(r"[ \t]+", " ", text).strip()


@lru_cache(2048)
def _lookup(word: str) -> tuple[str, ...]:
    """The allergen names for a word, allowing plurals and small spelling mistakes."""
    for form in (word, word.removesuffix("s"), word.removesuffix("es")):
        if form in FOODS:
            return FOODS[form]
    if len(word) >= 4 and word not in NOT_FOOD | NOT_TYPO:
        close = get_close_matches(word, FOODS, n=1, cutoff=0.8)
        if close:
            return FOODS[close[0]]
    return ()


# "no X", "without X": X may also be a food we can't check.
BEFORE_ANY = (r"\bno\b", r"\bwithout\b", r"\ball?erg(?:ic|y) (?:to|of)\b", r"\bavoid(?:ing)?\b", r"\bbina\b",
              r"\ball?ergic to [a-z, ]{1,40}? and (?:also )?to\b",
              r"\bintolerant (?:to|of)\b", r"\bnothing (?:with|containing)\b", r"\btraces? of\b")  # fmt: skip
# Softer wordings, only trusted for foods we know.
NOT = (r"(?<!why )(?:can't|cannot|cant|can not|won't|wont|will not|don't|dont|do not|doesn't|doesnt|does not|"
       r"shouldn't|shouldnt|should not|must not|mustn't|never|not|unable)")  # fmt: skip
BEFORE_KNOWN = (rf"\b{NOT} (?:(?:ever|really|usually|normally|actually|even|please|able|allowed|supposed|want|like|to) ){{0,4}}"
                r"(?:add|use|put|want|need|eat|eating|make (?:it|this|that|them) with|like|take|have|include|contain|give|get|send|serve|consume|order|bring|"
                r"tolerate|digest|handle|touch)\b",
                r"\bnothing\b", r"\b(?:every|any)thing (?:except|but)\b",
                r"\b(?:skip|hold|remove|exclude|minus|leave out)\b")  # fmt: skip
# "X free", "X nahi": the food comes first.
AFTER = (r"free\b", r"all?erg(?:y|ies|ic)\b", r"intoleran(?:t|ce)\b", r"se all?erg", r"(?:ki|ka) all?erg",
         r"(?:(?:bilkul|kabhi|bhi|to|toh|wala|wali|wale|cheez) ){0,3}(?<!to )(?<!toh )(?:nahi+n?|mat)\b",
         r"toh? (?:nahi+n?|mat)\b(?! hai\s*(?:$|[?.,!]|na\b|kya\b))", r"na (?:ho|hon|da+l\w*|dena|lagana|bhejna)\b", r"hata(?:o| do| dena)\b",
         r"avoid kar", r"se (?:problem|dikkat)\b(?! nahi)",
         r"(?:(?:is|are) )?not allowed\b", r"ke bina\b", r"(?:ke )?bagair\b")  # fmt: skip
JOIN = r"(?:\s*(?:,|&|/|\band\b|\bor\b|\baur\b|\bya\b|\bnor\b)\s*|\s+)"
# Between a cue and its food: "don't want [anything with] peanuts".
LEAD = re.compile(r"(?:\s*\b(?:me|us|any|the|a|added|all|more|it|anything|something|dish|dishes|food|items?|that|which|"
                  r"with|containing|contains?|has|have|having|using|eating|adding|made|of|from|in|traces?|"
                  r"crushed|roasted|raw|chopped|salted|boiled|toasted|grated|melted|"
                  r"(?:spicy|oily|fried) (?:food|items?|dishes|stuff) (?:or|and))\b(?=\s)){0,6}")  # fmt: skip
# Inside a list: "no dairy [products] or eggs", "no peanuts, [also] soy".
PADDING = re.compile(r"\s+(?:products?|items?|dishes|stuff|oil|sauce|also|either)\b")
LIST_WORD = re.compile(r"\s*(?:(?:no|any|the|also)\s+)?([a-z_']+)")
# After a food we don't know, "paneer tikka" is a dish asked for, not a refusal: "no onion, paneer tikka".
# This is the only reason to stop at a known food, so wordings nobody thought of block more, not less.
DISH = re.compile(r" (?:bhaji|bhature|biryani|bowl|brownie|burger|chaat|(?<=butter )chicken|chikki|curry|custard|"
                  r"dosa|dum|fried|fry|hakka|jamun|kathi|kebab|khichdi|kulcha|makhani|manchurian|masala|momos?|naan|noodles|omelette|"
                  r"pakoda|paratha|pasta|pav|pizza|pulao|puri|rice|rolls?|roti|salad|sandwich|shake|soup|thali|tikka|upma|"
                  r"vada|wrap)\b")  # fmt: skip
# Nobody orders a dish right after these, so there it is part of the refusal: "allergic to kiwi, fish curry and nuts".
STRICT = re.compile(r"all?erg|intoleran|\b(?:eat|eating|have|tolerate|digest|consume|touch)$")
ALLERGY = re.compile(r"all?erg|intoleran")
# Two words that can follow "allergic to milk and" without being a food.
NOT_AN_ALLERGY = set("vegetarian vegan jain hungry diabetic lactose starving also plus badly severely severe seriously serious highly really mildly mild".split())
OR = re.compile(r"\s*(?:,\s*)?(?:\b(?:or|nor|ya)\b|/)")
MAX_LISTED = 25  # words, so that a long message stays quick to read


def _ends_item(text: str, stop: int) -> bool:
    """Whether a listed item ends here. "And sesame." does; "and dosa please" is something else, and
    so is the name of a dish."""
    word = re.search(r"[a-z_']+$", text[:stop])
    return bool(re.match(r"\s*(?:$|[,.;!?&/]|(?:and|or|aur|ya|nor)\b)", text[stop:])) and not DISH.match(f" {word.group()}")


def _listed_after(text: str, start: int, unknown_too: bool, lookup, strict: bool, allergy: bool) -> tuple[list[str], int]:
    """The foods listed right after a cue, such as "peanuts, soy and milk". Returns where it ends."""
    found: list[str] = []
    first = True
    known = joined_by_or = joined = listed_unknown = False
    end = stop = start  # stop: where we are reading, end: after the last food found
    match = LIST_WORD.match(text, LEAD.match(text, start).end())
    for _ in range(MAX_LISTED):
        if not match:
            break
        word = match.group(1)
        names = lookup(word)
        if not names and (word in NOT_FOOD or len(word) <= 2):
            break
        if names and not (first or known or joined_by_or or strict) and DISH.match(text, match.end()):
            break
        stop = match.end()
        if names:
            found += names
            known = True
        elif first and unknown_too:
            found.append(word.removesuffix("s"))
        elif listed_unknown := allergy and joined and _ends_item(text, stop) and word not in NOT_AN_ALLERGY:
            found.append(word.removesuffix("s"))  # "allergic to mustard and sesame"
        if names or first or listed_unknown:
            end = stop
        first = False
        while padding := PADDING.match(text, stop):
            stop = padding.end()
        joined_by_or = bool(OR.match(text, stop))
        join = re.compile(JOIN).match(text, stop)
        joined = bool(join and join.group().strip())
        match = LIST_WORD.match(text, join.end()) if join else None
    return found, end if found else start


def _listed_before(text: str, stop: int, lookup) -> tuple[list[str], int]:
    """The known foods listed right before a cue, such as "peanut aur soy nahi"."""
    found: list[str] = []
    start = stop
    pattern = re.compile(rf"([a-z_]+){JOIN}?$")
    # A short window, since the search starts over for every word. No food is near 60 letters.
    while match := pattern.search(text[max(0, start - 60) : start]):
        names = lookup(match.group(1))
        if not names:
            break
        found += names
        start = max(0, start - 60) + match.start()
    return found, start


def _refused(text: str, lookup=_lookup) -> tuple[list[str], list[tuple[int, int]]]:
    """The foods the text says no to, and where it does."""
    found: list[str] = []
    spans = []
    for cues, unknown_too in ((BEFORE_ANY, True), (BEFORE_KNOWN, False)):
        for cue in cues:
            for match in re.finditer(cue, text):
                strict = bool(STRICT.search(match.group()))
                names, end = _listed_after(text, match.end(), unknown_too, lookup, strict, bool(ALLERGY.search(match.group())))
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


# "Nut allergy. Also egg."
MORE_AFTER = re.compile(r"\b(all?erg(?:y|ies))\b[\s.,]*(?:(?:and|also|aur|plus)\b[\s,]*)+([a-z_']+)(?=\s*(?:$|[.,;!?]|too\b))", re.IGNORECASE)


def _one_list(text: str, looser: bool = True) -> str:
    """Other ways to write a list become commas: "milk + egg". A dash or a semicolon may also start the
    order itself ("no peanuts; egg biryani"), so those count only when an allergy is mentioned. looser: brackets, "Egg too" and the like."""
    text = re.sub(r"[+|\\•·]", ",", re.sub(r"[\u2010\u2011]", " ", text))
    if looser and ALLERGY.search(text.lower()):
        text = re.sub(r"\.{2,}|…|[()\[\]]|\b(?:as well as|along with|together with)\b", ",", text, flags=re.IGNORECASE)
        text = MORE_AFTER.sub(lambda m: f"{m[1]} to {m[2]}" if _lookup(m[2].lower()) else m[0], text)
        text = re.sub(r"\bseeds?\b", " ", text, flags=re.IGNORECASE)
        text = re.sub(r"[.;](?=\s*[a-z_']+ (?:too|also|as well)\b)", ",", text, flags=re.IGNORECASE)
    if ALLERGY.search(text.lower()) or re.search(r"\bno\s+\w+[\u2012-\u2015\u2212]\w+", text.lower()):
        text = re.sub(r"[;\u2012-\u2015\u2212]|\.\s*(?=(?:and|also|aur|plus)\b)", ",", text, flags=re.IGNORECASE)
        text = re.sub(r",(?!\s*and\s+(?:also\s+)?to\b)\s*(?:(?:and|also|aur|plus)\b[\s,]*)+", ", ", text, flags=re.IGNORECASE)
    if looser:
        text = re.sub(r"\b(all?ergic to|all?erg(?:y|ies) to)\s*[:,][\s,]*", r"\1 ", text, flags=re.IGNORECASE)
    return re.sub(r",[\s,]*(?=,)", "", text)


def allergens(text: str) -> list[str]:
    """Read twice, because a looser reading that finds one food can hide what the plain one finds."""
    plain, looser = (_refused(_normalise(_one_list(text, way)))[0] for way in (False, True))
    return _ordered([*plain, *looser])


def merge(old: list[str], new: list[str]) -> list[str]:
    return _ordered([*old, *new])


NOT_MONEY = (r"(?!\d|[.,]\d)(?!\s*(?:min\b|mins\b|minute|hour|hr|sec|km|kms|star|people|person|pax|log|items?\b|"
             r"dishes|plates?|pieces?|pcs|calor|kcal|cal\b|%|am\b|pm\b|baje|degree|g\b|gm|grams?|ml\b))")  # fmt: skip
MONEY = r"(?P<currency>₹|\b(?:rs|inr)(?![a-z])\.?|\brupees?\b)?\s*"
NUMBER = rf"(?P<number>\d+(?:,\d{{3}})*(?:\.\d+)?)(?P<k>k\b)?{NOT_MONEY}"
CURRENCY_AFTER = r"\s*(?P<unit>₹|rs\b\.?|inr\b|rupees?\b|rupaye\b|rupay\b|/\-|bucks\b)?"
# Times, taken out before looking for prices: "30-40 minutes", "10:30 tak", "arriving within 45".
TIMES = (r"\b\d+\s*(?:-|–|to)\s*\d+\s*(?:min|hour|hr)\w*|\b\d{1,2}:\d{2}\b(?:\s*[ap]m\b)?(?:\s*(?:tak|se pehle)\b)?|"
         r"\b(?:arriv\w*|deliver\w*|reach\w*|come|comes|coming|here)\s+(?:in|within|by|before)\s+\d{1,2}\b(?!\s*(?:rs|rupee|₹|k\b)|[,.]?\d)")
MAX_CAP = 1_000_000  # above this it is no limit, and the database column would overflow
CUE_FIRST = (r"\b(?:under|below|within|less than|cheaper than|up ?to|max(?:imum)?(?: of)?|budget(?: is| of| hai)?|"
             r"(?:not?|nothing) (?:more|above|over)(?: than)?|at most|limit(?: is| of)?|"
             r"(?:don't|dont|do not|won't|wont|shouldn't|should not|can't|cannot|must not|mustn't|never|not) (?:[a-z]+ ){0,3}?"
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
            # A time or a count: "don't make me wait over 120", "don't send more than 40 rotis".
            if not (match["currency"] or match["unit"]):
                said = match.group()
                counted = re.match(r"\s*(?:rotis?|naans?|napkins?|tissues?|spoons?|forks?|sachets?|packets?|bottles?|box(?:es)?)\b",
                                   text[match.end():])  # fmt: skip
                if re.search(r"\bwait(?:ing)?\b", said):
                    continue
                if re.search(r"\b(?:take|send|bring|add)\b", said) and "anything" not in said and (number < 100 or counted):
                    continue
            if number > MAX_CAP:
                continue
            if number >= 30 or match["currency"] or match["unit"]:
                amounts.append(int(number))
    return min(amounts) if amounts else None


NO_NONVEG = r"\b(?:no|not|nothing|without|(?:don't|dont|do not|never) (?:eat|want|have|take)) (?:any )?nonveg\b"
VEG_STRONG = (r"\b(?:pure veg|veg only|only veg(?:etarian)?|vegetarian|vegan|shakahari|sirf veg|veg hi)\b|"
              rf"{NO_NONVEG}|\bnonveg (?:nahi|mat)\b")  # fmt: skip
VEG_OFF = (r"\bveg nahi\b(?! (?:hai|mil))|\b(?:don't|dont|do not|no longer) want veg\b|"
           r"\bnot (?:a )?vegetarian\b|\bnot (?:pure )?veg\b|\bveg(?: only)? (?:no longer|not needed|is off)\b|"
           r"\b(?:no need for|forget|drop) (?:the )?veg(?: only)?\b|\bnonveg\b|\banything is fine\b")  # fmt: skip
MEAT = (r"\b(?:eggs?|anda|ande|chicken|murgh|murga|mutton|lamb|meat|keema|fish|machli|machhli|prawns?|shrimp|crab|"
        r"lobster|jhinga|seafood|pork|beef|bacon)\b")  # fmt: skip


# "Does it have egg?" asks about a dish. "Can I get chicken biryani?" asks for one.
QUESTION = r"\?|^(?:does|do|is|are|has|kya|which|what|why|how)\b"
REQUEST = (r"(?<!don't )(?<!dont )(?<!do not )\b(?:want|get|order|add|give|can i|could i|i'll|let's|make it|instead|"
           r"chahiye|mangwa\w*|khila\w*)\b")  # fmt: skip


NEGATION = r"\b(?:no|not|never|without|unable|cannot|cant|dont|doesnt|wont|nahi+n?|mat|bina|\w+n't)\b"
MILD = r"\b(?:not|no) (?:(?:too|very|so|that|much) )*(?:spic\w+|hot|oily|sweet)\b|\b(?:spicy|tikha|teekha) nahi\b"
# "Not"s that are not about the meat: "can't you", "no, I want", "don't add raita", "chicken, not mutton".
OTHER_NOT = (r"\b(?:can't|cant|won't) you\b|^(?:no|nahi) (?=(?:i (?:want|need|said)|wait|get|give)\b)|"
             r"\b(?:don't|dont|do not) (?:add|send|put|include) (?:any )?(?!that|this|them)[a-z]{4,}(?=\s*(?:$|[,.;!?]|and\b))|"
             rf"\bnot {MEAT}(?=\s*(?:$|[.!?]))")


def _food_or_meat(word: str) -> tuple[str, ...]:
    return _lookup(word) or (("meat",) if re.fullmatch(MEAT + r"|nonveg", word) else ())


def veg_only(text: str) -> bool | None:
    """True: veg only from now on. False: it no longer applies. None: nothing said about it."""
    # Read as written and as one list; when they differ, the one that keeps meat out wins.
    readings = {_veg_only(text), _veg_only(_one_list(text))}
    return True if True in readings else None if None in readings else False


def _veg_only(text: str) -> bool | None:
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
    # What is left asks for meat only in a part of the message that has no other "not".
    text = re.sub(MONEY + NUMBER + CURRENCY_AFTER + CUE_LAST, " ", text)
    clauses = re.split(r"[.,;!?\n]|\b(?:but|lekin|par|instead)\b", re.sub(f"{MILD}|{OTHER_NOT}|{CUE_FIRST}{MONEY}{NUMBER}", " ", text))
    wanted = " , ".join(clause for clause in clauses if not re.search(NEGATION, clause))
    only_asks = re.search(QUESTION, text) and not re.search(REQUEST, text)
    if not only_asks and not re.search(r"all?erg", text) and re.search(MEAT + r"|\bnonveg\b", wanted):
        return False
    if re.search(r"\bveg(?:gie)?\b", text):
        return True
    return None


DECLINE = {"no", "nope", "nah", "cancel", "stop", "nahi", "nahin", "mat", "dont", "don't", "not", "nevermind",
           "chhodo", "chodo", "rehne"}  # fmt: skip
DECLINE_FILLER = set("""thanks thank you please pls it that this the order karo kar do na abhi ji bhai yaar now
yet place mind never i want to leave de rahne dena karna karein sorry ok okay""".split())


COUNTS = dict(zip(("two three four five six seven eight nine ten eleven twelve dozen teen char paanch "
                   "thirteen fourteen fifteen sixteen seventeen eighteen nineteen twenty chhe saat aath nau das").split(),
                  (2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 12, 3, 4, 5, *range(13, 21), *range(6, 11))))  # fmt: skip


def biggest_count(text: str) -> int | None:
    """The largest number in the message that could be a number of dishes (the cart takes up to 20 of one).
    "One" and "do" are left out: "a good one", "kar do"."""
    counts = [int(n) if n.isdecimal() else COUNTS.get(n, 0) for n in re.findall(r"(?<![\d.,])\d{1,2}(?![\d.,]*\d)|[a-z]+", text.lower())]
    return max((n for n in counts if 1 <= n <= 20), default=None)


def only_declines(text: str) -> bool:
    """True if the message says no and nothing else."""
    words = re.findall(r"[a-z']+|\d+|[^\s\x00-\x7f]", _normalise(text))
    return bool(words) and set(words) <= DECLINE | DECLINE_FILLER and bool(set(words) & DECLINE)


def mentions_cancel(text: str) -> bool:
    return "cancel" in text.lower()
