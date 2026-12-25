"""Cart rules. The food rules are the fake from conftest."""

import pytest
from sqlalchemy import select, update

from twiggy.errors import ServiceError
from twiggy.models import Cart, CartItem, Restaurant, User
from twiggy.services import carts, checkout

from shop import DAIRY, ELSEWHERE, FAR, HOME, PLAIN, SHUT, at_once, make_user, run
from test_catalogue import DISHES


@pytest.fixture
def sessions(app):
    return app.state.sessions


@pytest.fixture
def user(sessions):
    return make_user(sessions)


def refused(code, sessions, function, *args, **kwargs):
    with pytest.raises(ServiceError) as error:
        run(sessions, function, *args, **kwargs)
    assert error.value.code == code, error.value


def cart_row(sessions, user):
    with sessions.begin() as session:
        cart = session.get(Cart, user)
        items = {i.dish_id: i.quantity for i in session.scalars(select(CartItem).where(CartItem.user_id == user))}
        return cart, items


def test_add_update_view_and_empty(sessions, user):
    assert run(sessions, carts.view, user).items == []
    run(sessions, carts.add, user, PLAIN, 2, ["peanut-free please"])
    view = run(sessions, carts.add, user, PLAIN)
    assert [(i.dish_id, i.quantity) for i in view.items] == [(PLAIN, 3)]
    assert view.total == 3 * DISHES[PLAIN]["price"] and view.eta_minutes >= DISHES[PLAIN]["prep_minutes"]
    view = run(sessions, carts.add, user, DAIRY)
    assert view.total == 3 * DISHES[PLAIN]["price"] + DISHES[DAIRY]["price"]

    before, _ = cart_row(sessions, user)
    run(sessions, carts.update, user, PLAIN, 1)
    run(sessions, carts.update, user, PLAIN, 0)
    after, items = cart_row(sessions, user)
    assert items == {DAIRY: 1} and after.version == before.version + 2 and after.restaurant_id == HOME

    view = run(sessions, carts.update, user, DAIRY, 0)
    cart, items = cart_row(sessions, user)
    assert view.items == [] and items == {}
    assert cart.restaurant_id is None and cart.version > after.version


@pytest.mark.parametrize("quantity", [0, -1, 21])
def test_quantity_limits_on_add(sessions, user, quantity):
    refused("INVALID_QUANTITY", sessions, carts.add, user, PLAIN, quantity)


def test_quantity_limit_counts_repeat_adds(sessions, user):
    run(sessions, carts.add, user, PLAIN, 15)
    refused("INVALID_QUANTITY", sessions, carts.add, user, PLAIN, 6)
    refused("INVALID_QUANTITY", sessions, carts.update, user, PLAIN, 21)
    run(sessions, carts.add, user, PLAIN, 5)
    assert cart_row(sessions, user)[1] == {PLAIN: 20}


def test_missing_dishes(sessions, user):
    refused("DISH_NOT_FOUND", sessions, carts.add, user, "D9999")
    refused("NOT_IN_CART", sessions, carts.update, user, PLAIN, 1)
    refused("NOT_IN_CART", sessions, carts.update, user, PLAIN, 0)


def test_one_restaurant_per_cart(sessions, user):
    run(sessions, carts.add, user, PLAIN, avoid_allergens=["mustard"])
    refused("DIFFERENT_RESTAURANT", sessions, carts.add, user, ELSEWHERE)
    assert cart_row(sessions, user)[1] == {PLAIN: 1}
    run(sessions, carts.add, user, ELSEWHERE, replace_cart=True)
    cart, items = cart_row(sessions, user)
    assert items == {ELSEWHERE: 1} and cart.avoid_allergens == ["mustard"]


def test_diet_allergens_and_closed(sessions, user):
    refused("RESTAURANT_CLOSED", sessions, carts.add, user, SHUT)
    refused("ALLERGEN_BLOCKED", sessions, carts.add, user, DAIRY, avoid_allergens=["dairy"])
    run(sessions, carts.add, user, PLAIN, avoid_allergens=["dairy"])
    refused("ALLERGEN_BLOCKED", sessions, carts.add, user, DAIRY)  # remembered by the cart
    jain = make_user(sessions, diet="jain")
    blocked = next(d for d, row in DISHES.items() if row["veg_type"] != "veg" and row["restaurant_id"] == HOME)
    refused("DIET_BLOCKED", sessions, carts.add, jain, blocked)
    assert cart_row(sessions, jain) == (None, {})


def test_update_rechecks_the_rules(sessions, user):
    run(sessions, carts.add, user, DAIRY)
    run(sessions, lambda s: s.execute(update(User).values(allergens=["dairy"])))
    refused("ALLERGEN_BLOCKED", sessions, carts.update, user, DAIRY, 2)
    run(sessions, lambda s: s.execute(update(Restaurant).values(is_open=False)))
    refused("RESTAURANT_CLOSED", sessions, carts.update, user, DAIRY, 2)
    assert run(sessions, carts.update, user, DAIRY, 0).items == []


def test_new_allergen_flags_what_is_already_in_the_cart(sessions, user):
    run(sessions, carts.add, user, DAIRY)
    view = run(sessions, carts.add, user, PLAIN, avoid_allergens=["dairy"])
    flags = {i.dish_id: i.blocked_reason for i in view.items}
    assert flags == {DAIRY: "ALLERGEN_BLOCKED", PLAIN: None}
    assert any("ALLERGEN_BLOCKED" in w for w in view.warnings)
    with sessions.begin() as session:
        problems = checkout.recheck_cart(session, session.get(User, user))
    assert [p.code for p in problems] == ["ALLERGEN_BLOCKED"]


def test_another_city_is_a_warning_in_the_cart_and_a_problem_at_checkout(sessions, user):
    view = run(sessions, carts.add, user, FAR)
    assert any("OUT_OF_DELIVERY_AREA" in w for w in view.warnings)
    with sessions.begin() as session:
        problems = checkout.recheck_cart(session, session.get(User, user))
    assert [p.code for p in problems] == ["OUT_OF_DELIVERY_AREA"]


def test_carts_are_private(sessions, user):
    other = make_user(sessions)
    run(sessions, carts.add, user, PLAIN)
    assert run(sessions, carts.view, other).items == []
    refused("NOT_IN_CART", sessions, carts.update, other, PLAIN, 0)


def test_simultaneous_adds_cannot_mix_restaurants(concurrent_sessions):
    sessions = concurrent_sessions
    for _ in range(5):
        user = make_user(sessions)
        results = at_once(*(lambda d=d: run(sessions, carts.add, user, d) for d in (PLAIN, ELSEWHERE)))
        codes = [r.code for r in results if isinstance(r, ServiceError)]
        assert codes == ["DIFFERENT_RESTAURANT"]
        assert len(cart_row(sessions, user)[1]) == 1


def test_simultaneous_adds_cannot_pass_the_quantity_limit(concurrent_sessions):
    sessions = concurrent_sessions
    user = make_user(sessions)
    results = at_once(*[lambda: run(sessions, carts.add, user, PLAIN, 15)] * 2)
    assert [r.code for r in results if isinstance(r, ServiceError)] == ["INVALID_QUANTITY"]
    assert cart_row(sessions, user)[1] == {PLAIN: 15}


def test_rest_and_mcp(client, server, eval_token, mcp_calls):
    client.post("/api/signup", json={"email": "a@example.com", "password": "long enough"})
    client.patch("/api/profile", json={"city": "Bengaluru", "address": "1 Test Road"})
    assert client.post("/api/cart/items", json={"dish_id": PLAIN, "quantity": 2}).json()["items"][0]["quantity"] == 2
    assert client.put(f"/api/cart/items/{PLAIN}", json={"quantity": 3}).json()["items"][0]["quantity"] == 3
    assert client.get("/api/cart").json()["total"] == 3 * DISHES[PLAIN]["price"]
    assert client.post("/api/cart/items", json={"dish_id": PLAIN, "count": 2}).status_code == 422
    assert client.post("/api/cart/items", json={"dish_id": SHUT}).json()["code"] == "RESTAURANT_CLOSED"
    client.cookies.clear()
    assert client.get("/api/cart").status_code == 401

    add, change, view, closed = mcp_calls(
        eval_token(),
        [
            ("add_to_cart", {"item_id": PLAIN, "qty": 2}),
            ("update_cart_item", {"dish_id": PLAIN, "quantity": 4}),
            ("view_cart", {}),
            ("add_to_cart", {"dish_id": SHUT}),
        ],
    )
    assert add.structured_content["items"][0]["quantity"] == 2
    assert change.structured_content == view.structured_content
    assert view.structured_content["total"] == 4 * DISHES[PLAIN]["price"]
    assert closed.is_error and "RESTAURANT_CLOSED" in closed.content[0].text


def test_an_allergy_from_a_refused_add_is_not_forgotten(client, eval_token, mcp_calls):
    first, retry = mcp_calls(
        eval_token(),
        [("add_to_cart", {"dish_id": DAIRY, "avoid_allergens": ["dairy"]}), ("add_to_cart", {"dish_id": DAIRY})],
    )
    for result in (first, retry):
        assert result.is_error and "ALLERGEN_BLOCKED" in result.content[0].text

    client.post("/api/signup", json={"email": "b@example.com", "password": "long enough"})
    client.patch("/api/profile", json={"city": "Bengaluru", "address": "1 Test Road"})
    for body in ({"dish_id": DAIRY, "avoid_allergens": ["dairy"]}, {"dish_id": DAIRY}):
        assert client.post("/api/cart/items", json=body).json()["code"] == "ALLERGEN_BLOCKED"


def test_removing_the_blocked_dish_does_not_forget_the_allergy(sessions, user):
    run(sessions, carts.add, user, DAIRY)
    carts.remember_allergens(sessions, user, ["dairy"])  # as a refused preview leaves it
    view = run(sessions, carts.update, user, DAIRY, 0)
    assert view.items == [] and view.avoiding == ["dairy"]
    refused("ALLERGEN_BLOCKED", sessions, carts.add, user, DAIRY)


def test_an_allergy_given_to_search_covers_the_menu_and_the_cart(eval_token, mcp_calls):
    _, menu, add, cart = mcp_calls(
        eval_token(),
        [
            ("search_restaurants", {"avoid_allergens": ["dairy"]}),
            ("get_menu", {"restaurant_id": HOME}),
            ("add_to_cart", {"dish_id": DAIRY}),
            ("view_cart", {}),
        ],
    )
    assert {d["dish_id"]: d["allowed"] for d in menu.structured_content["dishes"]}[DAIRY] is False
    assert add.is_error and "dairy" in add.content[0].text
    assert cart.structured_content["avoiding"] == ["dairy"]


def test_the_user_can_clear_chat_allergies_but_not_the_profiles(client, sessions):
    client.post("/api/signup", json={"email": "c@example.com", "password": "long enough"})
    client.patch("/api/profile", json={"city": "Bengaluru", "address": "1 Test Road", "allergens": ["soy"]})
    client.post("/api/cart/items", json={"dish_id": DAIRY, "avoid_allergens": ["dairy"]})
    assert client.get("/api/cart").json()["avoiding"] == ["dairy", "soy"]
    assert client.delete("/api/cart/allergens").json()["avoiding"] == ["soy"]
    client.cookies.clear()
    assert client.delete("/api/cart/allergens").status_code == 401


def test_stored_allergens_have_a_limit(sessions, user):
    names = [f"thing {n}" for n in range(41)]
    carts.remember_allergens(sessions, user, names[:40])
    with pytest.raises(ServiceError) as error:
        carts.remember_allergens(sessions, user, names[40:])
    assert error.value.code == "TOO_MANY_ALLERGENS"
    assert cart_row(sessions, user)[0].avoid_allergens == sorted(names[:40])
    carts.remember_allergens(sessions, user, ["dairy"])  # one we can check always fits
    refused("ALLERGEN_BLOCKED", sessions, carts.add, user, DAIRY)


@pytest.mark.parametrize("before", [None, "emptied"])
def test_view_while_a_dish_is_being_added(sessions, user, before, monkeypatch):
    """The add commits after the view has read the cart row, before it reads the dishes."""
    if before:
        run(sessions, carts.add, user, PLAIN)
        run(sessions, carts.update, user, PLAIN, 0)
    real = carts.cart_lines

    def add_first(session, user_id):
        monkeypatch.setattr(carts, "cart_lines", real)
        run(sessions, carts.add, user, PLAIN)
        return real(session, user_id)

    monkeypatch.setattr(carts, "cart_lines", add_first)
    assert [i.dish_id for i in run(sessions, carts.view, user).items] == [PLAIN]


def test_an_allergy_is_kept_when_another_search_argument_is_invalid(eval_token, mcp_calls):
    bad, cart = mcp_calls(
        eval_token(), [("search_restaurants", {"avoid_allergens": ["dairy"], "limit": 100}), ("view_cart", {})]
    )
    assert bad.is_error and "INVALID_ARGUMENT" in bad.content[0].text
    assert cart.structured_content["avoiding"] == ["dairy"]


def test_too_many_unknown_allergens_do_not_lose_a_known_one(sessions):
    user = make_user(sessions)
    with pytest.raises(ServiceError):
        carts.remember_allergens(sessions, user, ["peanut", *(f"thing{n}" for n in range(60))])
    with sessions() as session:
        assert session.get(Cart, user).avoid_allergens == ["peanut"]
