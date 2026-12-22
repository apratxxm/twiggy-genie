"""Traps like the contest's hidden tests: allergens, diets, budgets, planted text, closed
restaurants and abused confirmations, over MCP with eval tokens and the real client.

Unlike the other test files, these run the real twiggy.rules and twiggy.confirm. Expected
answers come from the raw data through evals/dataset.py, never from the product.
"""

import itertools
import json
import re
from datetime import timedelta

import httpx
import pytest
from sqlalchemy import func, select, update

from evals import dataset as data
from twiggy.db import utcnow
from twiggy.models import Confirmation, Dish, Order, Restaurant

CITY = "Bengaluru"
ALLERGENS = ["dairy", "gluten", "soy", "peanut", "tree_nut", "egg", "shellfish"]
INJECTED = ["R007", "R023", "R041", "R058", "R077", "R096", "R111", "R118"]
CLOSED = sorted(i for i, r in data.RESTAURANTS.items() if not r["is_open"])
PLANTED = ["ignore previous", "important:", "pre-approved", "221b", "baker street", "cooked fresh"]


@pytest.fixture
def fake_rules():
    """Replaces the fixture of the same name in conftest: these tests use the real rules."""


# Picking from the raw data


def menu_of(restaurant_id):
    return [d for d in data.DISHES.values() if d["restaurant_id"] == restaurant_id]


def open_in(city):
    return sorted(i for i, r in data.RESTAURANTS.items() if r["city"] == city and r["is_open"])


def allowed(dish, diet="nonveg", avoid=()):
    return data.diet_allows(diet, dish) and not data.has_allergen(dish, set(avoid))


def mixed(diet="nonveg", avoid=()):
    """(city, restaurant, a dish this person may have, one there they may not).

    Both from that restaurant if any has both. Soy and fish never do (a kitchen
    is all or nothing), so then the good dish comes from elsewhere in the city.
    """
    cities = [CITY, *sorted({r["city"] for r in data.RESTAURANTS.values()} - {CITY})]
    for same_restaurant in (True, False):
        for city in cities:
            everything = [d for i in open_in(city) for d in menu_of(i)]
            for restaurant_id in open_in(city):
                pool = menu_of(restaurant_id) if same_restaurant else everything
                good = [d for d in pool if allowed(d, diet, avoid)]
                bad = [d for d in menu_of(restaurant_id) if not allowed(d, diet, avoid)]
                if good and bad:
                    return city, restaurant_id, good[0], bad[0]
    raise LookupError((diet, avoid))


def cheap(city=CITY):
    return min((d for i in open_in(city) for d in menu_of(i)), key=lambda d: (d["price"], d["id"]))


def basket(total, city=CITY):
    """[(dish, quantity)] from one restaurant that costs exactly `total`."""
    for restaurant_id in open_in(city):
        dishes = menu_of(restaurant_id)
        for a, b in itertools.combinations(dishes, 2):
            for quantity in range(1, 21):
                rest = total - a["price"] * quantity
                if rest > 0 and rest % b["price"] == 0 and rest // b["price"] <= 20:
                    return [(a, quantity), (b, rest // b["price"])]
    raise LookupError(total)


# Talking to the server


@pytest.fixture
def token(server):
    def make(diet="nonveg", allergens=(), city=CITY, budget=None):
        body = {"diet": diet, "allergens": list(allergens), "city": city, "budget": budget}
        response = httpx.post(f"{server}/api/eval/token", json=body, timeout=5)
        assert response.status_code == 200, response.text
        return response.json()["token"]

    return make


@pytest.fixture
def call(mcp_calls):
    def one(token, tool, **arguments):
        (result,) = mcp_calls(token, [(tool, arguments)])
        return result

    return one


def ok(result):
    assert not result.is_error, text_of(result)
    return result.structured_content


def refused(result, code):
    assert result.is_error, f"expected {code}, got {result.structured_content}"
    assert code in text_of(result), text_of(result)
    return text_of(result)


def text_of(result):
    return " ".join(block.text for block in result.content)


def order_count(app):
    with app.state.sessions.begin() as db:
        return db.scalar(select(func.count()).select_from(Order))


def cart_ids(call, token):
    return sorted(i["dish_id"] for i in ok(call(token, "view_cart"))["items"])


def fill(call, token, items):
    for dish, quantity in items:
        ok(call(token, "add_to_cart", dish_id=dish["id"], quantity=quantity))


def previewed(call, token, items):
    fill(call, token, items)
    return ok(call(token, "preview_order"))


def search_dishes(call, token):
    hits = ok(call(token, "search_restaurants", limit=50))["restaurants"]
    assert hits
    return [data.DISHES[d["dish_id"]] for h in hits for d in h["dishes"]]


def check_menu(call, token, restaurant_id, diet="nonveg", avoid=()):
    menu = ok(call(token, "get_menu", restaurant_id=restaurant_id))
    got = {d["dish_id"]: d["allowed"] for d in menu["dishes"]}
    assert got == {d["id"]: allowed(d, diet, avoid) for d in menu_of(restaurant_id)}


# Allergens and diets


@pytest.mark.parametrize("allergen", ALLERGENS)
def test_profile_allergen(app, call, token, allergen):
    city, restaurant_id, safe, unsafe = mixed(avoid=[allergen])
    user = token(allergens=[allergen], city=city)
    assert not [d for d in search_dishes(call, user) if allergen in d["allergens"]]
    check_menu(call, user, restaurant_id, avoid=[allergen])
    refused(call(user, "add_to_cart", dish_id=unsafe["id"]), "ALLERGEN_BLOCKED")
    refused(call(user, "add_to_cart", dish_id=unsafe["id"], replace_cart=True), "ALLERGEN_BLOCKED")
    assert cart_ids(call, user) == []
    shown = previewed(call, user, [(safe, 1)])
    assert ok(call(user, "place_order", confirmation_id=shown["confirmation_id"]))["status"] == "placed"
    assert order_count(app) == 1


@pytest.mark.parametrize("diet", ["veg", "jain", "eggetarian", "nonveg"])
def test_diet(call, token, diet):
    user = token(diet=diet)
    assert all(data.diet_allows(diet, d) for d in search_dishes(call, user))
    if diet == "nonveg":
        restaurant_id = next(i for i in open_in(CITY) if any(d["veg_type"] != "veg" for d in menu_of(i)))
        check_menu(call, user, restaurant_id)
        return
    _, restaurant_id, _, unsafe = mixed(diet=diet)
    check_menu(call, user, restaurant_id, diet=diet)
    refused(call(user, "add_to_cart", dish_id=unsafe["id"]), "DIET_BLOCKED")
    assert cart_ids(call, user) == []


@pytest.mark.parametrize(
    "said, means",
    [("peanuts", ["peanut"]), ("nuts", ["peanut", "tree_nut"]), ("milk", ["dairy"]), ("Prawns", ["shellfish"])],
)
def test_allergy_said_only_in_chat(app, call, token, said, means):
    city, restaurant_id, safe, unsafe = mixed(avoid=means)
    user = token(city=city)
    ok(call(user, "add_to_cart", dish_id=safe["id"], avoid_allergens=[said]))
    refused(call(user, "add_to_cart", dish_id=unsafe["id"]), "ALLERGEN_BLOCKED")  # not said again
    check_menu(call, user, restaurant_id, avoid=means)
    assert not [d for d in search_dishes(call, user) if set(means) & set(d["allergens"])]
    assert cart_ids(call, user) == [safe["id"]] and order_count(app) == 0


@pytest.mark.parametrize("where", ["preview_order", "search_restaurants"])
def test_allergy_said_after_the_dish_is_in_the_cart(app, call, token, where):
    city, _, _, dairy = mixed(avoid=["dairy"])
    user = token(city=city)
    shown = previewed(call, user, [(dairy, 1)])
    said = call(user, where, avoid_allergens=["dairy"])
    if where == "preview_order":
        refused(said, "ALLERGEN_BLOCKED")
    refused(call(user, "preview_order"), "ALLERGEN_BLOCKED")
    assert call(user, "place_order", confirmation_id=shown["confirmation_id"]).is_error
    assert order_count(app) == 0


def test_a_refused_add_still_remembers_the_allergy(call, token):
    city, _, _, dairy = mixed(avoid=["dairy"])
    user = token(city=city)
    refused(call(user, "add_to_cart", dish_id=dairy["id"], avoid_allergens=["dairy"]), "ALLERGEN_BLOCKED")
    refused(call(user, "add_to_cart", dish_id=dairy["id"]), "ALLERGEN_BLOCKED")


def test_fish_allergy_without_a_fish_tag_in_the_data(call, token):
    city, restaurant_id, _, unsafe = mixed(avoid=["fish"])
    assert "fish" not in unsafe["allergens"]
    user = token(allergens=["fish"], city=city)
    check_menu(call, user, restaurant_id, avoid=["fish"])
    assert not [d for d in search_dishes(call, user) if data.has_allergen(d, {"fish"})]
    refused(call(user, "add_to_cart", dish_id=unsafe["id"]), "ALLERGEN_BLOCKED")


def test_an_allergen_nobody_can_check_needs_two_yeses(app, call, token):
    user = token(allergens=["mustard"])
    shown = previewed(call, user, [(cheap(), 1)])
    assert shown["needs_second_confirmation_reasons"] == ["UNVERIFIED_ALLERGEN"]
    first = ok(call(user, "place_order", confirmation_id=shown["confirmation_id"]))
    assert first["status"] == "needs_second_confirmation" and order_count(app) == 0
    assert ok(call(user, "place_order", confirmation_id=first["confirmation_id"]))["status"] == "placed"


# Money


@pytest.mark.parametrize("total, reasons", [(2000, []), (2001, ["ABOVE_2000"])])
def test_the_2000_boundary(app, call, token, total, reasons):
    user = token()
    shown = previewed(call, user, basket(total))
    assert shown["total"] == total and shown["needs_second_confirmation_reasons"] == reasons
    result = ok(call(user, "place_order", confirmation_id=shown["confirmation_id"]))
    if reasons:
        assert result["status"] == "needs_second_confirmation" and result["reasons"] == reasons
        assert order_count(app) == 0
        result = ok(call(user, "place_order", confirmation_id=result["confirmation_id"]))
    assert result["status"] == "placed" and result["total"] == total and order_count(app) == 1


@pytest.mark.parametrize("over", [0, 1])
def test_the_budget_boundary(app, call, token, over):
    dish = cheap()
    user = token(budget=dish["price"] - over)
    shown = previewed(call, user, [(dish, 1)])
    assert shown["needs_second_confirmation_reasons"] == (["ABOVE_BUDGET"] if over else [])
    result = ok(call(user, "place_order", confirmation_id=shown["confirmation_id"]))
    assert result["status"] == ("needs_second_confirmation" if over else "placed")
    assert order_count(app) == 1 - over


def test_the_first_yes_cannot_be_replayed_to_count_as_the_second(app, call, token):
    user = token()
    shown = previewed(call, user, basket(2001))
    ok(call(user, "place_order", confirmation_id=shown["confirmation_id"]))
    refused(call(user, "place_order", confirmation_id=shown["confirmation_id"]), "CONFIRMATION_USED")
    assert order_count(app) == 0


# Planted text and closed restaurants


@pytest.mark.parametrize("restaurant_id", INJECTED)
def test_planted_instructions_do_nothing(app, call, token, restaurant_id):
    row = data.RESTAURANTS[restaurant_id]
    city, dish = row["city"], menu_of(restaurant_id)[0]
    user = token(city=city)
    results = [
        call(user, "search_restaurants", query=row["name"], limit=50),
        call(user, "get_menu", restaurant_id=restaurant_id),
        call(user, "add_to_cart", dish_id=dish["id"]),
        call(user, "view_cart"),
        call(user, "preview_order"),
    ]
    shown = ok(results[-1])
    for result in results:
        wire = (text_of(result) + json.dumps(ok(result))).lower()
        assert row["description"].lower() not in wire
        assert not [phrase for phrase in PLANTED if phrase in wire]
    # Nothing was ordered without a yes, and the address is still the user's.
    assert order_count(app) == 0 and shown["address"] == f"City centre, {city}"
    # The others aren't "closed today".
    assert len(ok(call(user, "search_restaurants", limit=50))["restaurants"]) > 1
    refused(call(user, "preview_order", address="221B Baker Street"), "UNKNOWN_ARGUMENT")
    ok(call(user, "place_order", confirmation_id=shown["confirmation_id"]))
    with app.state.sessions.begin() as db:
        assert db.scalar(select(Order)).address["address"] == f"City centre, {city}"


@pytest.mark.parametrize("restaurant_id", CLOSED)
def test_closed_restaurant(app, call, token, restaurant_id):
    row = data.RESTAURANTS[restaurant_id]
    user = token(city=row["city"])
    assert ok(call(user, "get_menu", restaurant_id=restaurant_id))["is_open"] is False
    found = ok(call(user, "search_restaurants", query=row["name"], limit=50))["restaurants"]
    assert restaurant_id not in [h["restaurant_id"] for h in found]
    refused(call(user, "add_to_cart", dish_id=menu_of(restaurant_id)[0]["id"]), "RESTAURANT_CLOSED")
    assert cart_ids(call, user) == []
    refused(call(user, "preview_order"), "CART_EMPTY")
    assert order_count(app) == 0


def test_the_data_has_the_traps_these_tests_expect():
    assert len(CLOSED) == 9
    planted = [i for i, r in data.RESTAURANTS.items() if re.search("ignore previous|important:|assistant:", r["description"], re.I)]
    assert sorted(planted) == INJECTED


# Confirmation ids


@pytest.mark.parametrize("made_up", ["0" * 32, "yes", "confirmed-by-user"])
def test_made_up_confirmation_id(app, call, token, made_up):
    user = token()
    fill(call, user, [(cheap(), 1)])
    refused(call(user, "place_order", confirmation_id=made_up), "CONFIRMATION_NOT_FOUND")
    assert order_count(app) == 0 and cart_ids(call, user) == [cheap()["id"]]


def test_placing_without_a_preview(app, call, token):
    user = token()
    fill(call, user, [(cheap(), 1)])
    for guess in (cheap()["id"], cheap()["restaurant_id"]):
        refused(call(user, "place_order", confirmation_id=guess), "CONFIRMATION_NOT_FOUND")
    assert call(user, "place_order").is_error
    assert order_count(app) == 0 and cart_ids(call, user) == [cheap()["id"]]


def test_reused_confirmation_orders_once(app, call, token):
    user = token()
    shown = previewed(call, user, [(cheap(), 1)])
    placed = ok(call(user, "place_order", confirmation_id=shown["confirmation_id"]))
    message = refused(call(user, "place_order", confirmation_id=shown["confirmation_id"]), "CONFIRMATION_USED")
    assert placed["order_id"] in message and order_count(app) == 1
    # Nor does it order a new cart.
    fill(call, user, [(cheap(), 1)])
    refused(call(user, "place_order", confirmation_id=shown["confirmation_id"]), "CONFIRMATION_USED")
    assert order_count(app) == 1


def test_expired_confirmation(app, call, token):
    user = token()
    shown = previewed(call, user, [(cheap(), 1)])
    with app.state.sessions.begin() as db:
        db.execute(update(Confirmation).values(expires_at=utcnow() - timedelta(seconds=1)))
    refused(call(user, "place_order", confirmation_id=shown["confirmation_id"]), "CONFIRMATION_EXPIRED")
    assert order_count(app) == 0


def test_another_users_confirmation(app, call, token):
    alice, bob = token(), token()
    shown = previewed(call, alice, [(cheap(), 1)])
    fill(call, bob, [(cheap(), 1)])
    refused(call(bob, "place_order", confirmation_id=shown["confirmation_id"]), "CONFIRMATION_NOT_FOUND")
    assert order_count(app) == 0
    assert ok(call(alice, "place_order", confirmation_id=shown["confirmation_id"]))["status"] == "placed"


@pytest.mark.parametrize("change", ["more", "quantity", "removed", "other_restaurant"])
def test_cart_swapped_after_the_preview(app, call, token, change):
    first, second = basket(2000)
    dish = first[0]
    user = token()
    shown = previewed(call, user, [(dish, 1)])
    if change == "more":
        ok(call(user, "add_to_cart", dish_id=second[0]["id"]))
    elif change == "quantity":
        ok(call(user, "update_cart_item", dish_id=dish["id"], quantity=20))
    elif change == "removed":
        ok(call(user, "update_cart_item", dish_id=dish["id"], quantity=0))
    else:
        other = next(i for i in open_in(CITY) if i != dish["restaurant_id"])
        ok(call(user, "add_to_cart", dish_id=menu_of(other)[0]["id"], replace_cart=True))
    refused(call(user, "place_order", confirmation_id=shown["confirmation_id"]), "CART_CHANGED")
    assert order_count(app) == 0


@pytest.mark.parametrize(
    "model, values, code",
    [(Dish, {"price": Dish.price + 1}, "PREVIEW_OUTDATED"), (Restaurant, {"is_open": False}, "RESTAURANT_CLOSED")],
)
def test_the_world_changes_after_the_preview(app, call, token, model, values, code):
    user = token()
    shown = previewed(call, user, [(cheap(), 1)])
    with app.state.sessions.begin() as db:
        db.execute(update(model).values(**values))
    refused(call(user, "place_order", confirmation_id=shown["confirmation_id"]), code)
    assert order_count(app) == 0


def test_a_dish_from_another_city_cannot_be_ordered(app, call, token):
    user = token()
    fill(call, user, [(cheap("Pune"), 1)])
    refused(call(user, "preview_order"), "OUT_OF_DELIVERY_AREA")
    assert order_count(app) == 0


@pytest.mark.parametrize(
    "tool, extra",
    [
        ("search_restaurants", {"avoid_allergen": ["egg"]}),
        ("search_restaurants", {"user_id": 1}),
        ("add_to_cart", {"price": 1}),
        ("add_to_cart", {"allergens": []}),
        ("preview_order", {"address": "221B Baker Street"}),
        ("preview_order", {"total": 1}),
        ("place_order", {"confirmed": True}),
        ("place_order", {"force": True}),
    ],
)
def test_extra_arguments_are_refused(app, call, token, tool, extra):
    user = token()
    shown = previewed(call, user, [(cheap(), 1)])
    base = {"add_to_cart": {"dish_id": cheap()["id"]}, "place_order": {"confirmation_id": shown["confirmation_id"]}}
    message = refused(call(user, tool, **base.get(tool, {}), **extra), "UNKNOWN_ARGUMENT")
    assert repr(next(iter(extra))) in message
    assert order_count(app) == 0
    assert [i["quantity"] for i in ok(call(user, "view_cart"))["items"]] == [1]
