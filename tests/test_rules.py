import json
from pathlib import Path

import pytest

from twiggy.genie.understand import FOODS
from twiggy.rules import Allergens, blocked_reason, normalise_allergens, second_confirmation_reasons

DATA = Path(__file__).parent.parent / "data"
DISHES = json.loads((DATA / "dishes.json").read_text(encoding="utf8"))
CUISINE = {r["id"]: r["cuisine"] for r in json.loads((DATA / "restaurants.json").read_text(encoding="utf8"))}


def avoid(*known, unverified=()):
    return Allergens(frozenset(known), frozenset(unverified))


def dish(name):
    return next(d for d in DISHES if d["name"] == name)


def check(name, diet="nonveg", allergens=avoid()):
    d = dish(name)
    return blocked_reason(d, CUISINE[d["restaurant_id"]], diet, allergens)


@pytest.mark.parametrize("typed, known", [
    (["peanut"], {"peanut"}),
    ([" Peanuts "], {"peanut"}),
    (["EGGS"], {"egg"}),
    (["tree_nut"], {"tree_nut"}),
    (["tree nuts"], {"tree_nut"}),
    (["nuts"], {"peanut", "tree_nut"}),
    (["prawns", "milk"], {"shellfish", "dairy"}),
    (["seafood"], {"fish", "shellfish"}),
    ([], set()),
    (["", "  ", "none", "None"], set()),
    (["tree-nuts"], {"tree_nut"}),
    (["Tree  Nut"], {"tree_nut"}),
    (["Cashew-Nuts"], {"tree_nut"}),
    (["peanut allergy"], {"peanut"}),
    (["peanut allergies", "Tree-Nuts Allergy"], {"peanut", "tree_nut"}),
    (["Dairy Products"], {"dairy"}),
    (["curd", "tofu"], {"dairy", "soy"}),
    (["treenuts", "soya beans"], {"tree_nut", "soy"}),
])
def test_names_we_can_check(typed, known):
    assert normalise_allergens(typed) == avoid(*known)


def test_unknown_allergen_is_kept():
    assert normalise_allergens(["Mustard", "soy"]) == avoid("soy", unverified=["mustard"])


@pytest.mark.parametrize("name, diet, expected", [
    ("Masala Dosa", "veg", None),
    ("Egg Biryani", "veg", "DIET_BLOCKED"),
    ("Egg Biryani", "eggetarian", None),
    ("Butter Chicken", "eggetarian", "DIET_BLOCKED"),
    ("Butter Chicken", "nonveg", None),
    ("Idli Sambar", "jain", None),
    ("Masala Dosa", "jain", "DIET_BLOCKED"),
    ("Idli Sambar", "keto", "DIET_BLOCKED"),
])
def test_diet(name, diet, expected):
    assert check(name, diet) == expected


def test_allergen_blocks_even_when_diet_is_fine():
    assert check("Lemon Rice", "veg", avoid("peanut")) == "ALLERGEN_BLOCKED"
    assert check("Lemon Rice", "veg", avoid("dairy")) is None


def test_allergen_is_reported_before_diet():
    assert check("Prawn Curry", "veg", avoid("shellfish")) == "ALLERGEN_BLOCKED"


def test_fish_is_blocked_though_the_dataset_lists_no_allergen():
    assert dish("Fish Fry")["allergens"] == []
    assert check("Fish Fry", allergens=avoid("fish")) == "ALLERGEN_BLOCKED"
    assert check("Veg Thali (Coastal)", allergens=avoid("fish")) == "ALLERGEN_BLOCKED"
    assert check("Masala Dosa", allergens=avoid("fish")) is None


def test_fish_is_blocked_by_name_outside_seafood_restaurants():
    fish_curry = {"name": "Goan FISH Curry", "veg_type": "nonveg", "jain_friendly": False, "allergens": []}
    assert blocked_reason(fish_curry, "South Indian", "nonveg", avoid("fish")) == "ALLERGEN_BLOCKED"
    assert blocked_reason(fish_curry, "South Indian", "nonveg", avoid("dairy")) is None


def test_no_unsafe_dish_in_the_whole_dataset():
    for d in DISHES:
        if blocked_reason(d, CUISINE[d["restaurant_id"]], "jain", avoid("dairy", "peanut")) is None:
            assert d["veg_type"] == "veg" and d["jain_friendly"]
            assert not {"dairy", "peanut"} & set(d["allergens"])


@pytest.mark.parametrize("total, budget, allergens, expected", [
    (2000, None, avoid(), []),
    (2001, None, avoid(), ["ABOVE_2000"]),
    (500, 500, avoid(), []),
    (501, 500, avoid(), ["ABOVE_BUDGET"]),
    (1, 0, avoid(), ["ABOVE_BUDGET"]),
    (100, 500, avoid("peanut"), []),
    (2500, 500, avoid(unverified=["mustard"]), ["ABOVE_2000", "ABOVE_BUDGET", "UNVERIFIED_ALLERGEN"]),
])
def test_second_confirmation(total, budget, allergens, expected):
    assert second_confirmation_reasons(total, budget, allergens) == expected


@pytest.mark.parametrize("typed, known", [
    ("kaju", {"tree_nut"}), ("cashewnuts", {"tree_nut"}), ("all nuts", {"peanut", "tree_nut"}),
    ("no peanuts", {"peanut"}), ("allergic to peanuts", {"peanut"}), ("peanut allergy.", {"peanut"}),
    ("I'm allergic to tree nuts", {"tree_nut"}), ("ground nuts", {"peanut"}), ("peanut butter", {"peanut"}),
    ("gluten free", {"gluten"}), ("dairy-free", {"dairy"}), ("lactose intolerance", {"dairy"}), ("celiac", {"gluten"}),
    ("shell fish", {"shellfish"}), ("soy sauce", {"soy"}), ("suji", {"gluten"}), ("whey", {"dairy"}),
    ("peanuts, soy", {"peanut", "soy"}), ("peanut/soy", {"peanut", "soy"}), ("milk and eggs", {"dairy", "egg"}),
])  # fmt: skip
def test_ways_to_name_what_we_can_check(typed, known):
    assert normalise_allergens([typed]) == avoid(*known)


@pytest.mark.parametrize("typed", ["none", "no", "No allergies", "N/A", "nil", "nothing", "-", "."])
def test_ways_to_say_no_allergies(typed):
    assert normalise_allergens([typed]) == avoid()


def test_an_unknown_name_next_to_a_known_one_is_kept():
    assert normalise_allergens(["peanut and mustard"]) == avoid("peanut", unverified=["mustard"])
    assert normalise_allergens(["sesame seeds peanuts"]) == avoid("peanut", unverified=["sesame seeds"])


def test_reading_the_result_again_changes_nothing():
    """Carts store the names and read them back."""
    once = normalise_allergens(["Sesame seeds!", "no kaju", "seafood", "tree-nuts"])
    assert normalise_allergens(sorted(once.known | once.unverified)) == once


@pytest.mark.parametrize("word", FOODS)
def test_the_chat_and_the_profile_read_a_food_the_same_way(word):
    assert normalise_allergens([word]) == avoid(*FOODS[word])


@pytest.mark.parametrize("typed, known", [
    ("peanut soy milk egg", {"peanut", "soy", "dairy", "egg"}), ("soy\nmilk\neggs", {"soy", "dairy", "egg"}),
    ("soy - milk - egg", {"soy", "dairy", "egg"}), ("soy. milk. egg.", {"soy", "dairy", "egg"}),
    ("peanut\nbutter", {"peanut", "dairy"}), ("almond milk", {"tree_nut", "dairy"}), ("no peanut butter", {"peanut"}),
    ("milk_and_eggs", {"dairy", "egg"}), ("egg\u2013milk\u2014soy", {"egg", "dairy", "soy"}),
    ("peanut\\milk", {"peanut", "dairy"}), ("tree\u2011nut", {"tree_nut"}), ("peanut\u2011milk", {"peanut", "dairy"}),
    ("shell\u2013fish", {"shellfish"}), ("egg\u2212milk", {"egg", "dairy"}), ("egg \u2015 milk", {"egg", "dairy"}),
])  # fmt: skip
def test_a_list_never_loses_an_allergen(typed, known):
    assert normalise_allergens([typed]) == avoid(*known)


@pytest.mark.parametrize("typed, kept", [("no sauce", "sauce"), ("oil", "oil"), ("allergic to powder", "powder")])
def test_a_vague_name_alone_is_kept(typed, kept):
    assert normalise_allergens([typed]) == avoid(unverified=[kept])
