"""What code reads from a message (twiggy/genie/understand.py)."""

import pytest

from twiggy.genie import understand


@pytest.mark.parametrize("text, cap", [
    ("under 300", 300),
    ("something below ₹300", 300),
    ("Rs. 300 max", 300),
    ("300 ke andar kuch mangwao", 300),
    ("₹300 ke andar", 300),
    ("300 se kam", 300),
    ("budget 300", 300),
    ("my budget is rs 1,200", 1200),
    ("make it under 400", 400),
    ("under 1k", 1000),
    ("max 250 rupees", 250),
    ("order something spicy under 300 that arrives in 30 minutes", 300),
    ("under 500, actually under 300", 300),
    ("in under 30 minutes", None),
    ("within 45 mins", None),
    ("delivered in 30 minutes", None),
    ("chicken biryani for 2", None),
    ("order 10 paneer biryanis for the office", None),
    ("order from Spice House 7", None),
    ("at most 2 items", None),
    ("within 5 km", None),
    ("under 500 calories", None),
    ("I have 300 friends", None),
    ("not over 300", 300),
    ("don't spend more than 300", 300),
    ("should not exceed 300", 300),
    ("lunch within 30-40 minutes", None),
    ("within 30 to 40 minutes", None),
    ("10:30 tak", None),
    ("lunch by 10:30 under 250", 250),
    ("arriving within 45", None),
    ("delivered within 300 rupees", 300),
    ("don't make me wait more than 45 minutes", None),
    ("under 1000000", 1_000_000),
    ("under 9999999999", None),
    ("under 5000k", None),
    ("under " + "9" * 400, None),
])  # fmt: skip
def test_price_cap(text, cap):
    assert understand.price_cap(text) == cap


@pytest.mark.parametrize("text, expected", [
    ("no peanuts", {"peanut"}),
    ("I am allergic to soy", {"soy"}),
    ("a dinner without dairy", {"dairy"}),
    ("gluten free please", {"gluten"}),
    ("jain food, gluten-free", {"gluten"}),
    ("peanut nahi", {"peanut"}),
    ("mungfali mat dalna", {"peanut"}),
    ("I'm lactose intolerant", {"dairy"}),
    ("no penuts", {"peanut"}),
    ("alergic to peanutt, no glutten", {"gluten", "peanut"}),
    ("no nuts", {"peanut", "tree_nut"}),
    ("no peanuts, soy or milk", {"peanut", "soy", "dairy"}),
    ("peanut aur soy nahi", {"peanut", "soy"}),
    ("doodh se allergy hai", {"dairy"}),
    ("I have a shellfish allergy", {"shellfish"}),
    ("can't eat eggs", {"egg"}),
    ("don't add cashews", {"tree_nut"}),
    ("kaju ke bina", {"tree_nut"}),
    ("no mushrooms", {"mushroom"}),
    ("allergic to sesame", {"sesame"}),
    ("peanuts, I'm allergic", {"peanut"}),
    ("I don't eat dairy", {"dairy"}),
    ("I don't eat peanuts", {"peanut"}),
    ("nothing with peanuts", {"peanut"}),
    ("leave out the peanuts", {"peanut"}),
    ("peanuts not allowed", {"peanut"}),
    ("peanuts are not allowed", {"peanut"}),
    ("should not contain nuts", {"peanut", "tree_nut"}),
    ("it shouldn't have soy", {"soy"}),
    ("mungfali na ho", {"peanut"}),
    ("peanut na dalna", {"peanut"}),
    ("not a problem", set()),
    ("I'll have fish", set()),
    ("no spicy food", set()),
    ("no hurry", set()),
    ("no problem, no rush", set()),
    ("no, thanks", set()),
    ("a peanut chikki please", set()),
    ("egg fried rice please", set()),
    ("paneer butter masala", set()),
])  # fmt: skip
def test_allergens(text, expected):
    assert set(understand.allergens(text)) == expected


def test_allergens_that_can_be_checked_are_never_cut_off():
    merged = understand.merge([f"food{i}" for i in range(30)], ["peanut"])
    assert merged[0] == "peanut" and len(merged) == understand.MAX_ALLERGENS


@pytest.mark.parametrize("text, expected", [
    ("veg only", True),
    ("I am vegetarian", True),
    ("a vegetarian dinner", True),
    ("sirf veg", True),
    ("no non-veg", True),
    ("non veg nahi", True),
    ("something veg", True),
    ("no chicken, veg only", True),
    ("I'm not vegetarian", False),
    ("veg only no longer applies", False),
    ("chicken biryani", False),
    ("egg fried rice", False),
    ("non veg is fine", False),
    ("no chicken", None),
    ("I don't eat chicken", None),
    ("I don't eat chicken or mutton", None),
    ("don't add chicken", None),
    ("I don't eat meat", None),
    ("chicken nahi chahiye", None),
    ("chicken mutton nahi", None),
    ("does it have egg?", None),
    ("is there egg in it", None),
    ("I don't eat non-veg", True),
    ("can I get chicken biryani?", False),
    ("no peanuts, chicken biryani", None),
    ("no chicken, get me fish", False),
    ("I'm allergic to egg", None),
    ("dinner for two", None),
])  # fmt: skip
def test_veg_only(text, expected):
    assert understand.veg_only(text) is expected


@pytest.mark.parametrize("text", ["no", "No thanks", "nahi", "cancel it", "don't order", "mat karo", "not now"])
def test_only_declines(text):
    assert understand.only_declines(text)


@pytest.mark.parametrize("text", ["no peanuts", "no, make it two", "yes", "cancel my last order and get dosa", ""])
def test_more_than_a_no(text):
    assert not understand.only_declines(text)
