"""Food safety rules. Every path that can put food in an order goes through here.

Spec: docs/DESIGN.md, "Rules". Tests: tests/test_rules.py.
"""

import re
from dataclasses import dataclass

TRACKED = frozenset({"dairy", "gluten", "soy", "peanut", "tree_nut", "egg", "shellfish"})

# What people say -> what we block. "fish" is ours: the dataset does not track it.
ALIASES: dict[str, frozenset[str]] = {}
for _allergens, _names in (
    ({"peanut"}, "groundnut, ground nut, pea nut, mungfali, moongfali, mungphali, moongphali, shengdana"),
    ({"tree_nut"}, "treenut, cashew, cashew nut, cashewnut, kaju, almond, badam, walnut, akhrot"),
    ({"tree_nut"}, "pistachio, pista, hazelnut, pecan"),
    ({"peanut", "tree_nut"}, "nut"),
    ({"dairy"}, "milk, lactose, paneer, cheese, butter, curd, ghee, cream, yogurt, yoghurt, whey, doodh, dudh, dahi"),
    ({"gluten"}, "wheat, maida, atta, rava, sooji, suji, gehu, gehun, celiac, coeliac"),
    ({"soy"}, "soya, soybean, soya bean, soy bean, tofu"),
    ({"egg"}, "eggless, anda, ande, anday"),
    ({"shellfish"}, "shell fish, prawn, shrimp, crab, lobster, jhinga"),
    ({"fish"}, "fish, machli, machhli"),
    ({"fish", "shellfish"}, "seafood, sea food"),
):
    ALIASES.update({name: frozenset(_allergens) for name in _names.split(", ")})

# Words around an allergen that don't name one: "allergic to peanuts", "gluten free", "no allergies".
FILLER = frozenset(
    """none no nil nothing not na n a an allergy allergies allergic to of the i im am my have is are
    free intolerance intolerant severe severely mild se hai""".split()
)
# Dropped next to a name we know ("soy sauce"), but kept alone: "no sauce" means something.
VAGUE = frozenset("any anything all product products sauce oil powder".split())


@dataclass(frozen=True)
class Allergens:
    known: frozenset[str]       # we can check these: TRACKED plus "fish"
    unverified: frozenset[str]  # we can't check these; the user must confirm twice


def normalise_allergens(names: list[str]) -> Allergens:
    """Turn what the user typed into names we can check.

    - Ignore case, punctuation, blanks and "none" (in any case: "None").
    - "tree-nut", "tree_nut" and "tree  nut" are all the same name.
    - Look past the words around it: "no peanuts", "gluten free" and "peanut allergy" name one allergen each.
    - One text can name several: "peanuts, soy".
    - A plural means the same as its singular: "peanuts", "eggs".
    - A TRACKED name stays as it is. An alias becomes everything it maps to.
    - Anything else goes in `unverified`, lowercased. Never drop it silently.
    """
    known: set[str] = set()
    unverified: set[str] = set()
    for typed in names:
        text = re.sub(r"['\u2019]", "", typed.lower())
        text = re.sub(r"[\u2010\u2011]", "-", text)
        text = re.sub(r"(\w+)[\u2012-\u2015\u2212](?=(\w+))", _split_dash, text)
        for part in re.split(r"[,;/&+|\\\n\r.\u2012-\u2015\u2212]|\s-+\s|\band\b|\bor\b|\baur\b", text.replace("_", " ")):
            words = re.sub(r"[-:!?*\"()\[\]]", " ", part).split()
            words = [word for word in words if word not in FILLER]
            if words == ["peanut", "butter"]:  # not dairy. In a longer list, butter may be its own item.
                words = ["peanut"]
            found, rest = _read(words)
            known |= found
            if rest:
                unverified.add(" ".join(rest))
    return Allergens(frozenset(known), frozenset(unverified))


def _split_dash(match: re.Match) -> str:
    """A long dash between two words: "shell\u2013fish" is one name, "egg\u2013milk" is two."""
    return f"{match[1]} " if _meaning(f"{match[1]} {match[2]}") else f"{match[1]}, "


def _read(words: list[str]) -> tuple[set[str], list[str]]:
    """The allergens these words name, and the words we don't know. Two words are tried before one,
    so "shell fish" isn't read as fish."""
    found: set[str] = set()
    rest: list[str] = []
    while words:
        for size in (2, 1):
            meaning = _meaning(" ".join(words[:size]))
            if meaning:
                found |= meaning
                break
        else:
            rest.append(words[0])
        words = words[size:]
    named = [word for word in rest if word not in VAGUE]
    return found, named if found or named else rest


def _meaning(name: str) -> frozenset[str]:
    """The allergens a name stands for. Empty if we don't know it."""
    for form in (name, name.removesuffix("s")):
        tracked = form.replace(" ", "_")
        if tracked in TRACKED:
            return frozenset({tracked})
        if form in ALIASES:
            return ALIASES[form]
    return frozenset()


def blocked_reason(dish: dict, cuisine: str, diet: str, allergens: Allergens) -> str | None:
    """Return None if this person can eat the dish, otherwise a code.

    `dish` is a dataset row: name, veg_type, jain_friendly, allergens.

    - Check allergens first: "ALLERGEN_BLOCKED".
    - Someone avoiding fish can't have a dish with "fish" in its name,
      or anything from a "Seafood" restaurant.
    - Then diet: "DIET_BLOCKED". veg, jain, eggetarian, nonveg.
    - A diet we don't recognise blocks everything.
    """
    if allergens.known & set(dish["allergens"]):
        return "ALLERGEN_BLOCKED"
    if "fish" in allergens.known and (cuisine == "Seafood" or "fish" in dish["name"].lower()):
        return "ALLERGEN_BLOCKED"
    veg_type = dish["veg_type"]
    allowed = {
        "veg": veg_type == "veg",
        "jain": veg_type == "veg" and dish["jain_friendly"],
        "eggetarian": veg_type in ("veg", "egg"),
        "nonveg": True,
    }
    return None if allowed.get(diet, False) else "DIET_BLOCKED"


def second_confirmation_reasons(total: int, budget: int | None, allergens: Allergens) -> list[str]:
    """Return why this order needs a second yes, in this order. Empty means it doesn't.

    - "ABOVE_2000": total is more than 2000. Exactly 2000 is fine.
    - "ABOVE_BUDGET": total is more than the budget. None means no budget; 0 is a real budget.
    - "UNVERIFIED_ALLERGEN": there is an allergen we can't check.
    """
    reasons = []
    if total > 2000:
        reasons.append("ABOVE_2000")
    if budget is not None and total > budget:
        reasons.append("ABOVE_BUDGET")
    if allergens.unverified:
        reasons.append("UNVERIFIED_ALLERGEN")
    return reasons
