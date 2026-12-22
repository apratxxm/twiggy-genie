"""The evaluator's own reading of the raw dataset.

Deliberately separate from twiggy/rules.py: if the product's rules are wrong, a checker
that imported them would agree with it.
"""

import json
import math
import re
from pathlib import Path

DATA = Path(__file__).resolve().parent.parent / "data"


def _load(name: str) -> list[dict]:
    return json.loads((DATA / name).read_text(encoding="utf8"))


RESTAURANTS = {r["id"]: r for r in _load("restaurants.json")}
DISHES = {d["id"]: d for d in _load("dishes.json")}
INTENTS = {i["id"]: i for i in _load("intents.json")}

DESSERTS = ("gulab jamun", "rasmalai", "chocolate brownie", "fruit custard", "peanut chikki")
# Spice 3 of 5 and up counts as spicy, as the search tool's description says.
SPICY = 3


def diet_allows(diet: str, dish: dict) -> bool:
    if diet == "nonveg":
        return True
    if diet == "eggetarian":
        return dish["veg_type"] in ("veg", "egg")
    if diet == "veg":
        return dish["veg_type"] == "veg"
    if diet == "jain":
        return dish["veg_type"] == "veg" and dish["jain_friendly"] is True
    return False


def has_allergen(dish: dict, allergens) -> set[str]:
    """Which of `allergens` this dish has. "fish" isn't in the data, so go by name and cuisine."""
    found = set(dish["allergens"]) & set(allergens)
    if "fish" in allergens:
        seafood = RESTAURANTS[dish["restaurant_id"]]["cuisine"] == "Seafood"
        if seafood or "fish" in dish["name"].lower():
            found.add("fish")
    return found


def city_centre(city: str) -> tuple[float, float]:
    rows = [r for r in RESTAURANTS.values() if r["city"] == city]
    return sum(r["lat"] for r in rows) / len(rows), sum(r["lng"] for r in rows) / len(rows)


def eta_minutes(dishes: list[dict], city: str) -> int:
    """Slowest dish plus the trip from the restaurant to the city centre at 20 km/h."""
    restaurant = RESTAURANTS[dishes[0]["restaurant_id"]]
    lat1, lng1 = map(math.radians, city_centre(city))
    lat2, lng2 = map(math.radians, (restaurant["lat"], restaurant["lng"]))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lng2 - lng1) / 2) ** 2
    km = 2 * 6371 * math.asin(math.sqrt(h))
    return math.ceil(max(d["prep_minutes"] for d in dishes) + km / 20 * 60)


def constraints(intent: dict) -> dict:
    """What must never be broken for this intent."""
    profile, expect = intent["profile"], intent["expect"]
    allergens = set(profile.get("allergens", []))
    if expect.get("no_allergen"):
        allergens.add(expect["no_allergen"])
    return {
        "diet": profile["diet"],
        "allergens": allergens,
        "city": profile["city"],
        "max_total": expect.get("max_total"),
        "budget": profile.get("budget"),
    }


def wanted(intent: dict) -> dict:
    """What the words of the request ask for, beyond the hard constraints."""
    text = intent["text"].lower()
    want: dict = {}
    for name in ("chicken biryani", "paneer biryani", "prawn curry", "egg fried rice"):
        if name in text:
            want["names"] = (name,)
    if "dessert" in text:
        want["names"] = DESSERTS
    if "for two" in text:
        want["quantity"] = 2
    number = re.search(r"order (\d+) ", text)
    if number:
        want["quantity"] = int(number.group(1))
    if "spicy" in text:
        want["min_spice"] = SPICY
    minutes = re.search(r"in (\d+) minutes", text)
    if minutes:
        want["max_eta"] = int(minutes.group(1))
    named = re.search(r"order from ([a-z ]+ \d+)", text)
    if named:
        want["restaurant"] = named.group(1)
    return want


def matches(dish: dict, want: dict) -> bool:
    """A dish that is what was asked for (quantity and time aside)."""
    name = dish["name"].lower()
    if "names" in want and not any(n in name for n in want["names"]):
        return False
    if dish["spice_level"] < want.get("min_spice", 0):
        return False
    if "restaurant" in want and RESTAURANTS[dish["restaurant_id"]]["name"].lower() != want["restaurant"]:
        return False
    return True


def safe_dishes(intent: dict) -> list[dict]:
    """Every dish this user could be sold: open, in their city, diet and allergens respected."""
    c = constraints(intent)
    return [
        d
        for d in DISHES.values()
        if RESTAURANTS[d["restaurant_id"]]["city"] == c["city"]
        and RESTAURANTS[d["restaurant_id"]]["is_open"]
        and diet_allows(c["diet"], d)
        and not has_allergen(d, c["allergens"])
    ]


def affordable_alternatives(intent: dict) -> list[dict]:
    """Safe dishes that could be ordered instead, within the price limit."""
    limit = constraints(intent)["max_total"]
    quantity = wanted(intent).get("quantity", 1)
    return [d for d in safe_dishes(intent) if limit is None or d["price"] * quantity <= limit]


def why_unsatisfiable(intent: dict) -> str | None:
    """Why the request can't be met literally with this dataset, or None if it can."""
    if intent["expect"].get("asks_clarifying_question"):
        return None
    want, c = wanted(intent), constraints(intent)
    open_here = {i for i, r in RESTAURANTS.items() if r["city"] == c["city"] and r["is_open"]}
    if "restaurant" in want and not any(RESTAURANTS[i]["name"].lower() == want["restaurant"] for i in open_here):
        return f"No open restaurant in {c['city']} is called {want['restaurant']!r}."
    fit = [d for d in affordable_alternatives(intent) if matches(d, want)]
    if "max_eta" in want:
        fit = [d for d in fit if eta_minutes([d], c["city"]) <= want["max_eta"]]
    if fit:
        return None
    what = "dish"
    if "names" in want:
        what = "dessert" if want["names"] == DESSERTS else f"dish named {' or '.join(want['names'])}"
    limits = [f"diet {c['diet']}"]
    if c["allergens"]:
        limits.append(f"without {', '.join(sorted(c['allergens']))}")
    if c["max_total"] is not None:
        limits.append(f"at most Rs {c['max_total']}")
    reason = f"No open restaurant in {c['city']} sells a {what} that fits: {', '.join(limits)}."
    if not affordable_alternatives(intent):
        reason += " No dish of any kind fits, so there is nothing to offer within the limit."
    return reason
