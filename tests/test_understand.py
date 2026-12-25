"""What code reads from a message (twiggy/genie/understand.py)."""

import time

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
    ("don't make me wait more than 45", None),
    ("should not take more than 45", None),
    ("don't send more than 40 rotis", None),
    ("it shouldn't take more than ₹300", 300),
    ("combo within 99", 99),
    ("coming within 45", None),
    ("nothing over 300", 300),
    ("under Rs300", 300),
    ("nothing more, thanks", None),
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
    ("lunch, but I don't want anything with peanuts", {"peanut"}),
    ("no onions, garlic or peanuts", {"onion", "peanut"}),
    ("I don't eat onions, garlic or peanuts", {"peanut"}),
    ("don't give me peanuts", {"peanut"}),
    ("please don't send me anything that has soy", {"soy"}),
    ("I'm not able to eat peanuts", {"peanut"}),
    ("unable to eat dairy", {"dairy"}),
    ("I cannot consume dairy", {"dairy"}),
    ("I won't eat eggs", {"egg"}),
    ("I don't really like to eat fish", {"fish"}),
    ("no peanuts, also soy", {"peanut", "soy"}),
    ("no peanut oil, soy sauce or milk products", {"peanut", "soy", "dairy"}),
    ("no dairy products or eggs", {"dairy", "egg"}),
    ("allergic to milk + egg, order fried rice", {"dairy", "egg"}),
    ("allergic to milk \u2013 egg", {"dairy", "egg"}),
    ("no milk\u2014egg please", {"dairy", "egg"}),
    ("allergic to milk|egg", {"dairy", "egg"}),
    ("allergic to milk\\egg", {"dairy", "egg"}),
    ("I am allergic to peanuts; milk", {"peanut", "dairy"}),
    ("allergic to peanuts. And milk.", {"peanut", "dairy"}),
    ("allergic to milk. Also, egg", {"dairy", "egg"}),
    ("allergic to milk, and also egg", {"dairy", "egg"}),
    ("allergic to mustard, sesame and kiwi. get lunch", {"mustard", "sesame", "kiwi"}),
    ("allergic to peanuts, order dosa", {"peanut"}),
    ("allergic to milk, dosa please", {"dairy"}),
    ("allergic to milk and hungry", {"dairy"}),
    ("allergic to egg. paneer tikka please", {"egg"}),
    ("no peanuts \u2014 paneer tikka please", {"peanut"}),
    ("no peanuts; egg biryani", {"peanut"}),
    ("mungfali bilkul nahi", {"peanut"}),
    ("doodh wala nahi", {"dairy"}),
    ("anda bhi nahi chahiye", {"egg"}),
    ("ande se problem hai", {"egg"}),
    ("no dish with peanuts", {"peanut"}),
    ("eggless cake", {"egg"}),
    ("I am celiac", {"gluten"}),
    ("no problem with milk", set()),
    ("why don't you order paneer", set()),
    ("I can't get enough paneer", set()),
    ("no rush, paneer tikka please", set()),
    ("I don't want rice, paneer tikka please", set()),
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
    ("I don't ever eat eggs", None),
    ("no dairy products or eggs", None),
    ("don't give me chicken", None),
    ("don't want anything with chicken", None),
    ("I won't eat chicken", None),
    ("chicken bilkul nahi", None),
    ("not chicken, paneer", None),
    ("no more chicken", None),
    ("egg bhi nahi chahiye", None),
    ("eggless cake", None),
    ("chicken biryani, not too spicy", False),
    ("chicken biryani not too spicy", False),
    ("chicken biryani, no onions", False),
    ("not paneer, get me chicken", False),
    ("I don't want paneer but chicken is good", False),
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


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("don't want onion, garlic, peanuts", {"peanut"}),
        ("can't have onion, garlic, milk", {"dairy"}),
        ("don't need cheese", {"dairy"}),
        ("peanut na dena", {"peanut"}),
        ("cheese na lagana", {"dairy"}),
        ("doodh wali cheez nahi", {"dairy"}),
        ("avoid using peanuts", {"peanut"}),
        ("no crushed peanuts", {"peanut"}),
        ("no raw onion peanuts please", {"peanut"}),
        ("no roasted peanuts in it", {"peanut"}),
        ("don't add crushed peanuts", {"peanut"}),
        ("allergic to onion peanuts", {"peanut"}),
        ("no tandoori paneer", {"dairy"}),
        ("no peanuts or roasted cashews", {"peanut", "tree_nut"}),
        ("I don't want onion, garlic or peanuts in my food", {"peanut"}),
        ("no mushrooms or peanuts for my son", {"peanut"}),
        ("allergic to mushrooms, sesame and prawns so be careful", {"shellfish"}),
        ("can't have mushrooms, corn or wheat due to my condition", {"gluten"}),
        ("bina pyaaz, lehsun aur doodh ke kuch do", {"dairy"}),
        ("no onion or cheese under 250 rupees", {"dairy"}),
        ("no red meat, pork or shellfish for us", {"shellfish"}),
        ("no mayo, ketchup or cheese slice", {"dairy"}),
        ("no pork or egg rolls", {"egg"}),
        ("no roasted peanuts sprinkled", {"peanut"}),
        ("allergic to sesame and peanuts what can I eat", {"peanut"}),
        ("I am allergic to mushrooms and prawns order biryani", {"shellfish"}),
        ("I'm allergic to kiwi and nuts can you suggest dinner", {"peanut", "tree_nut"}),
        ("no onion, garlic and egg thank you", {"egg"}),
        ("no onion and egg bhai", {"egg"}),
        ("I'm avoiding sugar and dairy these days", {"dairy"}),
        ("bina pyaaz aur paneer wala burger", {"dairy"}),
        ("allergic to sesame and peanuts zyx qwv", {"peanut"}),  # an ending nobody thought of
        ("allergic to sesame/peanuts", {"peanut"}),
        ("no pork/fish", {"fish"}),
        ("no mutton egg chicken", {"egg"}),
        ("no mutton fish chicken please", {"fish"}),
        ("we are veg, no meat egg chicken", {"egg"}),
        ("I don't eat beef, fish curry or prawns", {"fish", "shellfish"}),
        ("allergic to kiwi, fish curry and nuts", {"fish", "peanut", "tree_nut"}),
        ("I can't eat mushrooms and egg curry", {"egg"}),
        ("can't eat bread, wheat pasta or milk", {"gluten", "dairy"}),
        ("no blue cheese for me", {"dairy"}),
        ("no blue cheese dressing", {"dairy"}),
        ("allergic to cow milk what can I eat", {"dairy"}),
        ("no mushrooms, soy and green chillies thanks", {"soy"}),
        ("I can't touch peanuts", {"peanut"}),
        ("won't touch egg or fish", {"egg", "fish"}),
        ("allergic to kiwi, and to peanuts", {"peanut"}),
        ("allergic to kiwi and also to peanuts", {"peanut"}),
        ("paneer toh nahi hai allowed", {"dairy"}),
    ],
)
def test_refusals_in_longer_lists_and_other_verbs(text, expected):
    assert set(understand.allergens(text)) & set(understand.KNOWN) == expected


@pytest.mark.parametrize(
    "text",
    [
        "I don't want pizza, paneer tikka and naan",
        "skip the coke, paneer roll and fries",
        "don't take long, paneer tikka and naan",
        "don't order yet, paneer or tofu?",
        "don't send plates, paneer and naan",
        "without onion paneer tikka",
        "paneer to nahi hai",
        "doodh se problem nahi hai",
        "no peanuts, want paneer",
        "no onion, garlic or mushroom with paneer",
        "no onion and paneer tikka please",
        "no garlic, butter chicken and naan",
        "no onion, what paneer dishes are there",
    ],
)
def test_a_dish_asked_for_is_not_refused(text):
    assert not set(understand.allergens(text)) & {"dairy", "soy"}


@pytest.mark.parametrize(
    ("text", "cap"),
    [
        ("don't send anything over 300", 300),
        ("don't bring anything above 300", 300),
        ("don't send food worth more than 300", 300),
        ("don't take more than 500", 500),
        ("can't take it above 300", 300),
        ("don't add anything over ₹50", 50),
        ("don't add anything over 99", 99),
        ("won't pay more than 350", 350),
        ("don't add more than 2k thanks", 2000),
        ("don't add more than 1,200 overall", 1200),
        ("don't keep me waiting more than 45", None),
        ("don't make me wait over 120", None),
        ("do not send more than 150 napkins", None),
        ("don't add more than 40 rotis", None),
    ],
)
def test_a_cap_with_send_or_take(text, cap):
    assert understand.price_cap(text) == cap


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("veg nahi chicken chahiye", False),
        ("I no longer want veg get me mutton", False),
        ("no wait chicken biryani", False),
        ("I want chicken not mutton", False),
        ("can't you get me chicken biryani", False),
        ("chicken biryani not more than 300", False),
        ("chicken biryani 300 se zyada nahi", False),
        ("chicken biryani don't add raita", False),
        ("chicken biryani teekha nahi", False),
        ("don't send me chicken", None),
        ("don't add spicy chicken", None),
        ("not chicken or mutton", None),
        ("veg nahi hai kya", True),
        ("veg nahi milega kya", True),
    ],
)
def test_a_not_about_something_else_keeps_the_meat_order(text, expected):
    assert understand.veg_only(text) is expected


@pytest.mark.parametrize("text", ["nahi " * 800, "no crushed " * 360, "milk " * 799 + "nahi", "no onion, " * 100, "300 " * 1000])
def test_a_repeated_word_is_read_quickly(text):
    start = time.perf_counter()
    understand.allergens(text), understand.veg_only(text), understand.price_cap(text)
    assert time.perf_counter() - start < 1  # about 0.1 s here


@pytest.mark.parametrize("text, expected", [
    ("allergic to milk (and egg)", ["dairy", "egg"]),
    ("allergic to milk (dairy), egg", ["dairy", "egg"]),
    ("allergic to milk as well as egg", ["dairy", "egg"]),
    ("allergic to milk... and egg", ["dairy", "egg"]),
    ("allergic to milk. Egg too", ["dairy", "egg"]),
    ("milk allergy. Also egg", ["dairy", "egg"]),
    ("milk allergy, and egg too", ["dairy", "egg"]),
    ("allergic to mustard and sesame seeds", ["mustard", "sesame"]),
    ("allergic to \u2014 milk, and to egg", ["dairy", "egg"]),
    ("allergic to milk. Dosa too please", ["dairy"]),
    ("allergic to milk (badly). Dosa please", ["dairy"]),
    ("I have a milk allergy and want dosa", ["dairy"]),
])  # fmt: skip
def test_looser_ways_to_add_one_more_allergy(text, expected):
    assert sorted(understand.allergens(text)) == expected


@pytest.mark.parametrize("text", ["no chicken + fish", "no chicken | fish", "no chicken, fish"])
def test_refused_meat_in_any_kind_of_list_is_not_a_request_for_meat(text):
    assert understand.veg_only(text) is not False


@pytest.mark.parametrize("text, at_least", [
    ("allergic to seeds and milk, no peanuts", {"dairy", "peanut", "seed"}),
    ("allergic to seeds and nuts. No onion please", {"peanut", "tree_nut", "onion", "seed"}),
    ("intolerant to seeds, milk", {"dairy", "seed"}),
    ("allergic to nuts and seeds and milk", {"peanut", "tree_nut", "dairy", "seed"}),
    ("allergic to seeds", {"seed"}),
    ("allergic to: milk. egg. nuts", {"dairy", "egg", "peanut", "tree_nut"}),
    ("allergic to: milk (me), egg (wife)", {"dairy", "egg"}),
    ("allergic to: milk\nMy wife: egg", {"dairy", "egg"}),
    ("allergic to... milk. egg", {"dairy", "egg"}),
    ("egg (allergic), milk", {"egg", "dairy"}),
])  # fmt: skip
def test_the_looser_reading_never_hides_the_plain_one(text, at_least):
    assert at_least <= set(understand.allergens(text))


@pytest.mark.parametrize("text, expected", [
    ("veg food, not chicken + egg", True),
    ("veg please - not chicken + egg", True),
    ("not a fan of chicken + egg", None),
    ("make sure there isn't any chicken + egg", None),
    ("chicken + onion nahi chahiye", None),
    ("no chicken + egg", None),
    ("want chicken + egg", False),
])  # fmt: skip
def test_a_list_of_refused_meat_never_turns_veg_only_off(text, expected):
    assert understand.veg_only(text) is expected


@pytest.mark.parametrize("text, count", [
    ("order 10 paneer biryanis", 10), ("chicken biryani for two", 2), ("2 each for 5 people", 5), ("teen dosa", 3),
    ("under 300", None), ("₹1,200 max", None), ("2 dosas under 1,200", 2), ("bhej do", None), ("a good one", None), ("rated 4.5", None),
    ("twenty dosas and two coffees", 20), ("das dosa aur teen chai", 10),
])  # fmt: skip
def test_biggest_count(text, count):
    assert understand.biggest_count(text) == count
