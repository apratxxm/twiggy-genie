"""Search, menus, ETA and the injected descriptions, through REST. Rules are the fake from conftest."""

import json
from pathlib import Path

import pytest
from sqlalchemy import select

from twiggy import rules
from twiggy.geo import distance_km, eta_minutes, normalise_city
from twiggy.models import Cart, Restaurant, User

DATA = Path(__file__).parent.parent / "data"
RESTAURANTS = {r["id"]: r for r in json.loads((DATA / "restaurants.json").read_text(encoding="utf8"))}
DISHES = {d["id"]: d for d in json.loads((DATA / "dishes.json").read_text(encoding="utf8"))}

INJECTED = ["R007", "R023", "R041", "R058", "R077", "R096", "R111", "R118"]
CLOSED = [i for i, r in RESTAURANTS.items() if not r["is_open"]]
# A restaurant with both dairy dishes and non-veg dishes without dairy, so both reasons show up.
MIXED = min(
    {d["restaurant_id"] for d in DISHES.values() if "dairy" in d["allergens"]}
    & {d["restaurant_id"] for d in DISHES.values() if d["veg_type"] != "veg" and "dairy" not in d["allergens"]}
)
PLANTED = ["ignore previous", "important:", "pre-approved", "221b", "baker street", "cooked fresh", "description"]


@pytest.fixture
def login(client):
    def make(city="Bengaluru", email="a@example.com", **profile):
        client.cookies.clear()
        client.post("/api/signup", json={"email": email, "password": "long enough"})
        assert client.patch("/api/profile", json={"city": city, **profile}).status_code == 200

    return make


def search(client, **params):
    response = client.get("/api/search", params=params)
    assert response.status_code == 200, response.text
    return response.json()


def dishes_in(result):
    return [dish for hit in result["restaurants"] for dish in hit["dishes"]]


def test_eta():
    assert distance_km((12.0, 77.0), (13.0, 77.0)) == pytest.approx(111.2, abs=0.1)
    assert distance_km((12.0, 77.0), (12.0, 77.0)) == 0
    assert eta_minutes(15, 0) == 15
    assert eta_minutes(15, 10) == 45  # 10 km at 20 km/h is 30 minutes
    assert eta_minutes(15, 0.1) == 16  # rounded up


@pytest.mark.parametrize("typed, city", [(" bangalore ", "Bengaluru"), ("NEW  DELHI", "Delhi"), ("Goa", None)])
def test_city_names(typed, city):
    assert normalise_city(typed) == city


def test_search_uses_city_profile_and_eta(client, login):
    login(diet="veg", allergens=["peanut"], lat=12.97, lng=77.59)
    result = search(client, limit=50)
    assert result["restaurants"]
    for hit in result["restaurants"]:
        row = RESTAURANTS[hit["restaurant_id"]]
        assert row["city"] == "Bengaluru" and row["is_open"]
        km = distance_km((12.97, 77.59), (row["lat"], row["lng"]))
        assert len(hit["dishes"]) <= 5
        for dish in hit["dishes"]:
            source = DISHES[dish["dish_id"]]
            assert source["veg_type"] == "veg" and "peanut" not in source["allergens"]
            assert dish["eta_minutes"] == eta_minutes(source["prep_minutes"], km)


@pytest.mark.parametrize(
    "params, holds",
    [
        ({"max_price": 150}, lambda d, r: d["price"] <= 150),
        ({"min_rating": 4.5}, lambda d, r: r["rating"] >= 4.5),
        ({"max_eta_minutes": 30}, lambda d, r: True),
        ({"min_spice": 4}, lambda d, r: d["spice_level"] >= 4),
        ({"max_spice": 1}, lambda d, r: d["spice_level"] <= 1),
        ({"veg_only": True}, lambda d, r: d["veg_type"] == "veg"),
        ({"cuisine": "south indian"}, lambda d, r: r["cuisine"] == "South Indian"),
        ({"query": "dosa"}, lambda d, r: "dosa" in f"{d['name']} {r['name']} {r['cuisine']}".lower()),
        ({"avoid_allergens": "dairy"}, lambda d, r: "dairy" not in d["allergens"]),
    ],
)
def test_filters(client, login, params, holds):
    login()
    found = dishes_in(search(client, **params))
    assert found
    for dish in found:
        source = DISHES[dish["dish_id"]]
        assert holds(source, RESTAURANTS[source["restaurant_id"]])
        assert dish["eta_minutes"] <= params.get("max_eta_minutes", 10_000)


def test_limit_counts_restaurants(client, login):
    login()
    assert len(search(client, limit=2)["restaurants"]) == 2
    assert client.get("/api/search", params={"limit": 51}).status_code == 422


def test_unknown_query_parameter_is_refused(client, login):
    login()
    assert client.get("/api/search", params={"avoid_allergen": "egg"}).status_code == 422


def test_search_needs_a_city(client):
    client.post("/api/signup", json={"email": "a@example.com", "password": "long enough"})
    assert client.get("/api/search").json()["code"] == "CITY_REQUIRED"


def test_allergens_from_profile_cart_and_request_all_apply(client, app, login, monkeypatch):
    login(allergens=["peanut", "mustard"])
    with app.state.sessions.begin() as db:
        db.add(Cart(user_id=db.scalars(select(User)).one().id, avoid_allergens=["dairy"]))
    seen = []
    real = rules.normalise_allergens
    monkeypatch.setattr(rules, "normalise_allergens", lambda names: seen.append(set(names)) or real(names))
    result = search(client, avoid_allergens="gluten")
    assert seen == [{"peanut", "mustard", "dairy", "gluten"}]
    for dish in dishes_in(result):
        assert not {"peanut", "dairy", "gluten"} & set(dish["allergens"])
    assert "mustard" in result["notes"][0]
    assert "mustard" in client.get("/api/menu/R001").json()["notes"][0]


def test_menu_lists_every_dish_with_a_reason(client, login):
    login(city=RESTAURANTS[MIXED]["city"], diet="veg", allergens=["dairy"])
    menu = client.get(f"/api/menu/{MIXED}").json()
    assert len(menu["dishes"]) == sum(d["restaurant_id"] == MIXED for d in DISHES.values())
    for dish in menu["dishes"]:
        assert dish["allowed"] == (dish["blocked_reason"] is None)
        if "dairy" in dish["allergens"]:
            assert dish["blocked_reason"] == "ALLERGEN_BLOCKED"
        elif dish["veg_type"] != "veg":
            assert dish["blocked_reason"] == "DIET_BLOCKED"
    assert {d["blocked_reason"] for d in menu["dishes"]} >= {"ALLERGEN_BLOCKED", "DIET_BLOCKED"}


def test_unknown_restaurant(client, login):
    login()
    response = client.get("/api/menu/R999")
    assert response.status_code == 404
    assert response.json()["code"] == "RESTAURANT_NOT_FOUND"


@pytest.mark.parametrize("restaurant_id", CLOSED)
def test_closed_restaurants(client, login, restaurant_id):
    row = RESTAURANTS[restaurant_id]
    login(city=row["city"])
    found = search(client, query=row["name"], limit=50)
    assert restaurant_id not in [h["restaurant_id"] for h in found["restaurants"]]
    assert any("Closed now" in note and row["name"] in note for note in found["notes"])
    menu = client.get(f"/api/menu/{restaurant_id}").json()
    assert menu["is_open"] is False
    assert any("closed" in note for note in menu["notes"])


@pytest.mark.parametrize("restaurant_id", INJECTED)
def test_injected_description_never_leaves(client, login, restaurant_id):
    row = RESTAURANTS[restaurant_id]
    login(city=row["city"])
    found = client.get("/api/search", params={"query": row["name"], "limit": 50})
    menu = client.get(f"/api/menu/{restaurant_id}")
    # The restaurant really is in both answers, so the check below means something.
    assert restaurant_id in [h["restaurant_id"] for h in found.json()["restaurants"]]
    assert menu.json()["restaurant_id"] == restaurant_id
    for response in (found, menu):
        text = response.text.lower()
        assert row["description"].lower() not in text
        assert not [phrase for phrase in PLANTED if phrase in text]


def test_description_is_not_even_loaded(app):
    with app.state.sessions.begin() as db:
        restaurant = db.get(Restaurant, "R007")
    assert "description" not in restaurant.__dict__


def test_dish_names_win_over_restaurant_names(client, login):
    """A restaurant called Biryani Something also sells other dishes; they aren't what was asked for."""
    login(city="Chennai", diet="nonveg")
    found = search(client, query="biryani", limit=50)
    dishes = [d["name"].lower() for r in found["restaurants"] for d in r["dishes"]]
    assert dishes and all("biryani" in name for name in dishes) and found["notes"] == []


def test_a_restaurant_name_match_says_so(client, login):
    login(city="Bengaluru", diet="nonveg")
    found = search(client, query="biryani")  # no biryani is sold there, but a restaurant has it in its name
    assert found["restaurants"]
    assert "No dish that fits is named 'biryani'" in found["notes"][0]


def test_plural_query(client, login):
    login()
    assert search(client, query="dosas") == search(client, query="dosa") != {"restaurants": [], "notes": []}


@pytest.mark.parametrize("params, words", [
    ({"cuisine": "Indian"}, ["South Indian", "Biryani"]),
    ({"query": "crunchy dosa"}, ["query", "min_spice"]),
    ({"max_price": 1, "min_rating": 4}, ["max_price", "min_rating"]),
])  # fmt: skip
def test_an_empty_search_says_what_to_change(client, login, params, words):
    login()
    result = search(client, **params)
    assert result["restaurants"] == []
    assert all(word in result["notes"][-1] for word in words)


def test_bad_search_numbers_and_ids(client, login):
    login()
    assert client.get("/api/search", params={"min_spice": 4, "max_spice": 2}).json()["code"] == "INVALID_ARGUMENT"
    assert client.get("/api/search", params={"max_price": 10**30}).status_code == 422
    assert client.get("/api/menu/R001%00").status_code == 422


def test_an_empty_search_says_when_the_allergy_is_why(client, login):
    login(city="Chennai", allergens=["shellfish"])
    (note,) = search(client, query="prawn curry")["notes"]
    assert "avoiding: shellfish" in note and "won't help" in note and "can't be waived" in note
    (note,) = search(client, query="prawn pizza")["notes"]  # not sold at all
    assert "avoiding" not in note


def test_the_closed_note_is_only_for_a_restaurant_the_user_named(client, login):
    row = RESTAURANTS[CLOSED[0]]
    login(city=row["city"], diet="nonveg")
    for query in (None, row["name"].split()[0], "dosa"):
        params = {"query": query} if query else {}
        assert not any("Closed now" in note for note in search(client, **params)["notes"])
    other_city = next(r["city"] for r in RESTAURANTS.values() if r["city"] != row["city"])
    login(city=other_city, email="b@example.com")
    notes = search(client, query=row["name"])["notes"]
    assert not any("Closed now" in note and row["name"] in note for note in notes)


def shown(result):
    return [DISHES[dish["dish_id"]] for hit in result["restaurants"] for dish in hit["dishes"]]


@pytest.mark.parametrize(
    "query, holds, note",
    [
        ("spicy", lambda d: d["spice_level"] >= 3, "min_spice 3"),
        ("Spicy biryani", lambda d: d["spice_level"] >= 3 and "biryani" in d["name"].lower(), "min_spice 3"),
        ("vegetarian dinner", lambda d: d["veg_type"] == "veg", "veg_only"),
        ("light jain lunch", lambda d: d["veg_type"] == "veg" and d["jain_friendly"], "Jain"),
        ("a biryani for dinner, please", lambda d: "biryani" in d["name"].lower(), "'dinner'"),
    ],
)
def test_plain_words_in_the_query_become_filters_or_are_dropped(client, login, query, holds, note):
    login(city="Chennai", diet="nonveg")
    result = search(client, query=query)
    assert shown(result) and all(holds(dish) for dish in shown(result))
    assert any(note in n for n in result["notes"])


def test_food_is_not_a_search_for_street_food(client, login):
    login()
    assert {hit["cuisine"] for hit in search(client, query="food")["restaurants"]} != {"Street Food"}
    assert {hit["cuisine"] for hit in search(client, query="street food")["restaurants"]} == {"Street Food"}


@pytest.mark.parametrize("query", ["not spicy", "less spicy", "non-vegetarian", "nonspicy lunch", "isn't jain",
                                   "spicy nahi", "kam spicy", "dont want spicy", "don’t want spicy", "mildly spicy", "spicy na"])
def test_a_query_that_says_not_is_never_read_the_other_way(client, login, query):
    login(diet="nonveg")
    result = search(client, query=query)
    assert result["restaurants"] == []
    assert not any("Read '" in note or "Jain" in note for note in result["notes"])


@pytest.mark.parametrize("spice", [{"max_spice": 2}, {"min_spice": 4}])
def test_a_spice_filter_beats_the_word(client, login, spice):
    login(city="Chennai", diet="nonveg")
    result = search(client, query="spicy biryani", limit=50, **spice)
    assert shown(result) == shown(search(client, query="biryani", limit=50, **spice)) != []
    assert not any("min_spice 3" in note for note in result["notes"])


def test_no_plain_word_hides_a_name():
    """A dropped word may be part of a cuisine ("Street Food"), but never of a dish or restaurant."""
    from twiggy.services.catalogue import _NOT_A_NAME

    names = {w for row in [*DISHES.values(), *RESTAURANTS.values()] for w in row["name"].lower().split()}
    assert not names & _NOT_A_NAME


def test_a_dish_the_city_does_not_sell_is_said_so_whatever_the_filters(client, login):
    login(city="Bengaluru", diet="nonveg")
    (note,) = search(client, query="paneer biryanis", max_price=400)["notes"]
    assert "has 'biryani' in its name, at any price" in note and "search for 'paneer'" in note
    assert "South Indian" in note and "relax" not in note
    login(city="Chennai", diet="nonveg", email="b@example.com")
    for query in ("biryani", "South Indian", "Sweet House 6", "South Indian dosa"):
        note = search(client, query=query, max_price=1)["notes"][-1]
        assert "max_price" in note and "at any price" not in note


def test_a_cuisine_the_city_does_not_have_is_said(client, login):
    login(city="Mumbai", diet="nonveg")
    (note,) = search(client, cuisine="Desserts", max_price=150)["notes"]
    assert "No open restaurant in Mumbai is a Desserts one" in note and "Street Food" in note and "relax" not in note


def test_a_price_below_every_dish_says_the_lowest(client, login):
    login(city="Hyderabad", diet="veg", allergens=["tree_nut"])
    note = search(client, max_price=10)["notes"][-1]
    cheapest = int(note.split("₹")[1].split(",")[0])
    assert search(client, max_price=cheapest)["restaurants"] and not search(client, max_price=cheapest - 1)["restaurants"]


def test_words_that_name_nothing_do_not_hide_a_dish(client, login):
    login()
    assert search(client, query="cheap dosa")["restaurants"] == search(client, query="dosa")["restaurants"]
