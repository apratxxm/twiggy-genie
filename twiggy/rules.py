"""Food safety rules. Every path that can put food in an order goes through here.

Spec: docs/DESIGN.md, "Rules". Tests: tests/test_rules.py.
"""

from dataclasses import dataclass

TRACKED = frozenset({"dairy", "gluten", "soy", "peanut", "tree_nut", "egg", "shellfish"})

# What people say -> what we block. "fish" is ours: the dataset does not track it.
ALIASES: dict[str, set[str]] = {
    "fish": {"fish"},
    "seafood": {"fish", "shellfish"}, "sea food": {"fish", "shellfish"},
    "prawn": {"shellfish"}, "shrimp": {"shellfish"}, "crab": {"shellfish"}, "lobster": {"shellfish"},
    "nut": {"peanut", "tree_nut"},
    "groundnut": {"peanut"},
    "tree nut": {"tree_nut"}, "treenut": {"tree_nut"},
    "cashew": {"tree_nut"}, "almond": {"tree_nut"}, "walnut": {"tree_nut"}, "pistachio": {"tree_nut"},
    "cashew nut": {"tree_nut"}, "hazelnut": {"tree_nut"}, "pecan": {"tree_nut"},
    "milk": {"dairy"}, "lactose": {"dairy"}, "paneer": {"dairy"}, "cheese": {"dairy"}, "butter": {"dairy"},
    "curd": {"dairy"}, "ghee": {"dairy"}, "cream": {"dairy"}, "yogurt": {"dairy"}, "yoghurt": {"dairy"},
    "dairy product": {"dairy"}, "milk product": {"dairy"},
    "wheat": {"gluten"}, "maida": {"gluten"}, "atta": {"gluten"}, "rava": {"gluten"}, "sooji": {"gluten"},
    "soya": {"soy"}, "soybean": {"soy"}, "soya bean": {"soy"}, "tofu": {"soy"},
}


@dataclass(frozen=True)
class Allergens:
    known: frozenset[str]       # we can check these: TRACKED plus "fish"
    unverified: frozenset[str]  # we can't check these; the user must confirm twice


def normalise_allergens(names: list[str]) -> Allergens:
    """Turn what the user typed into names we can check.

    - Ignore case, outer spaces, blanks and "none" (in any case: "None").
    - "tree-nut", "tree_nut" and "tree  nut" are all the same name.
    - Ignore a final "allergy": "peanut allergy" means peanut.
    - A plural means the same as its singular: "peanuts", "eggs".
    - A TRACKED name stays as it is. An alias becomes everything it maps to.
    - Anything else goes in `unverified`, lowercased. Never drop it silently.
    """
    known: set[str] = set()
    unverified: set[str] = set()
    for typed in names:
        name = " ".join(typed.lower().replace("-", " ").replace("_", " ").split())
        name = name.removesuffix(" allergy").removesuffix(" allergies")
        if name in ("", "none"):
            continue
        meaning = _meaning(name) or _meaning(name.removesuffix("s"))
        if meaning:
            known |= meaning
        else:
            unverified.add(name)
    return Allergens(frozenset(known), frozenset(unverified))


def _meaning(name: str) -> set[str]:
    """The allergens a name stands for. Empty if we don't know it."""
    tracked = name.replace(" ", "_")
    return {tracked} if tracked in TRACKED else ALIASES.get(name, set())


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
