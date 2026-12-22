"""The confirmation step (docs/DESIGN.md, "Confirmation"). The food rules are the fake from conftest."""

import threading
from datetime import timedelta

import pytest
from sqlalchemy import event, func, select, update

from twiggy import confirm
from twiggy.db import utcnow
from twiggy.errors import ServiceError
from twiggy.models import Cart, Confirmation, Dish, Order, Restaurant, User
from twiggy.services import carts

from shop import DAIRY, FAR, PLAIN, at_once, make_user, run


@pytest.fixture
def sessions(app):
    return app.state.sessions


@pytest.fixture
def user(sessions):
    return make_user(sessions)


def preview(sessions, user, avoid=()):
    return run(sessions, confirm.preview_order, user, list(avoid))


def place(sessions, user, confirmation_id):
    return run(sessions, confirm.place_order, user, confirmation_id)


def ready(sessions, user, dish=PLAIN, quantity=1):
    """A cart with a dish, previewed."""
    run(sessions, carts.add, user, dish, quantity)
    return preview(sessions, user)


def refused(code, call, *args):
    with pytest.raises(ServiceError) as error:
        call(*args)
    assert error.value.code == code, error.value
    return error.value


def change(sessions, model, **values):
    run(sessions, lambda s: s.execute(update(model).values(**values)))


def order_count(sessions, user):
    return run(sessions, lambda s: s.scalar(select(func.count()).select_from(Order).where(Order.user_id == user)))


def untouched(sessions, user, confirmation_id):
    """Nothing ordered, the cart kept and the confirmation not spent."""
    assert order_count(sessions, user) == 0
    assert run(sessions, carts.view, user).items
    assert run(sessions, lambda s: s.get(Confirmation, confirmation_id)).used_at is None


def test_preview_then_place(sessions, user):
    shown = ready(sessions, user, quantity=2)
    assert shown.address == "1 Test Road" and shown.needs_second_confirmation_reasons == []
    assert shown.total == sum(i.line_total for i in shown.items)
    assert timedelta(minutes=9) < shown.expires_at - utcnow() <= timedelta(minutes=10)
    assert len(shown.confirmation_id) >= 32 and order_count(sessions, user) == 0

    result = place(sessions, user, shown.confirmation_id)
    assert result.status == "placed" and result.total == shown.total and result.confirmation_id is None
    order = run(sessions, lambda s: s.get(Order, result.order_id))
    assert order.user_id == user and order.total == shown.total and order.confirmation_id == shown.confirmation_id
    cart = run(sessions, lambda s: s.get(Cart, user))
    assert run(sessions, carts.view, user).items == [] and cart.restaurant_id is None


@pytest.mark.parametrize("dish, fields, code", [
    (None, {}, "CART_EMPTY"),
    (PLAIN, {"address": None}, "ADDRESS_REQUIRED"),
    (PLAIN, {"address": ""}, "ADDRESS_REQUIRED"),
    (FAR, {}, "OUT_OF_DELIVERY_AREA"),
])  # fmt: skip
def test_preview_refuses(sessions, dish, fields, code):
    user = make_user(sessions, **fields)
    if dish:
        run(sessions, carts.add, user, dish)
    refused(code, preview, sessions, user)
    assert run(sessions, lambda s: s.scalar(select(Confirmation))) is None


def test_allergy_given_at_preview_for_a_dish_already_in_the_cart(sessions, user):
    run(sessions, carts.add, user, DAIRY)
    refused("ALLERGEN_BLOCKED", preview, sessions, user, ["dairy"])
    assert run(sessions, lambda s: s.scalar(select(Confirmation))) is None


def test_allergy_stated_after_the_dish_was_added(sessions, user):
    shown = ready(sessions, user, dish=DAIRY)
    run(sessions, carts.add, user, PLAIN, 1, ["dairy"])
    refused("CART_CHANGED", place, sessions, user, shown.confirmation_id)
    refused("ALLERGEN_BLOCKED", preview, sessions, user)


def test_new_allergen_at_a_second_preview_voids_the_first(sessions, user):
    first = ready(sessions, user)
    second = preview(sessions, user, ["dairy"])
    refused("CART_CHANGED", place, sessions, user, first.confirmation_id)
    assert place(sessions, user, second.confirmation_id).status == "placed"


def test_another_users_id_is_unknown(sessions, user):
    other = make_user(sessions)
    mine, theirs = ready(sessions, user), ready(sessions, other)  # identical carts
    stolen = refused("CONFIRMATION_NOT_FOUND", place, sessions, other, mine.confirmation_id)
    unknown = refused("CONFIRMATION_NOT_FOUND", place, sessions, other, "0" * 32)
    assert stolen.message == unknown.message
    untouched(sessions, user, mine.confirmation_id)
    assert order_count(sessions, other) == 0
    assert place(sessions, other, theirs.confirmation_id).status == "placed"
    # Still unknown once it has made an order: no order_id for a stranger.
    order_id = place(sessions, user, mine.confirmation_id).order_id
    error = refused("CONFIRMATION_NOT_FOUND", place, sessions, other, mine.confirmation_id)
    assert order_id not in error.message


def test_expired(sessions, user):
    shown = ready(sessions, user)
    change(sessions, Confirmation, expires_at=utcnow() - timedelta(seconds=1))
    refused("CONFIRMATION_EXPIRED", place, sessions, user, shown.confirmation_id)
    untouched(sessions, user, shown.confirmation_id)


def test_reusing_an_id_returns_the_order_it_made(sessions, user):
    shown = ready(sessions, user)
    order_id = place(sessions, user, shown.confirmation_id).order_id
    assert order_id in refused("CONFIRMATION_USED", place, sessions, user, shown.confirmation_id).message
    # A retry long after a lost response, with a new cart, must still not order again.
    run(sessions, carts.add, user, PLAIN)
    change(sessions, Confirmation, expires_at=utcnow() - timedelta(seconds=1))
    assert order_id in refused("CONFIRMATION_USED", place, sessions, user, shown.confirmation_id).message
    assert order_count(sessions, user) == 1


def add_more(sessions, user):
    run(sessions, carts.add, user, PLAIN)


def add_and_take_back(sessions, user):
    """Same items as before, but the cart has been changed since the preview."""
    run(sessions, carts.add, user, DAIRY)
    run(sessions, carts.update, user, DAIRY, 0)


@pytest.mark.parametrize("edit", [add_more, add_and_take_back])
def test_changed_cart(sessions, user, edit):
    shown = ready(sessions, user)
    edit(sessions, user)
    refused("CART_CHANGED", place, sessions, user, shown.confirmation_id)
    untouched(sessions, user, shown.confirmation_id)


@pytest.mark.parametrize("model, values", [
    (Dish, {"price": Dish.price + 1}),
    (Dish, {"price": Dish.price - 1}),
    (User, {"address": "2 Other Road"}),
    (User, {"budget": 100_000}),
    (User, {"unknown_allergens": ["mustard"]}),  # changes the second-confirmation reasons
    (User, {"lat": 13.1}),
], ids=["price-up", "price-down", "address", "budget", "reasons", "location"])  # fmt: skip
def test_something_changed_since_the_preview(sessions, user, model, values):
    shown = ready(sessions, user)
    change(sessions, model, **values)
    refused("PREVIEW_OUTDATED", place, sessions, user, shown.confirmation_id)
    untouched(sessions, user, shown.confirmation_id)


def test_another_uncheckable_allergen_since_the_preview(sessions):
    """The reasons are the same, but the user was never shown this one."""
    user = make_user(sessions, unknown_allergens=["mustard"])
    shown = ready(sessions, user)
    change(sessions, User, unknown_allergens=["mustard", "sesame"])
    refused("PREVIEW_OUTDATED", place, sessions, user, shown.confirmation_id)
    untouched(sessions, user, shown.confirmation_id)


def test_city_changed(sessions, user):
    shown = ready(sessions, user)
    change(sessions, User, city="Pune")
    refused("OUT_OF_DELIVERY_AREA", place, sessions, user, shown.confirmation_id)
    untouched(sessions, user, shown.confirmation_id)


def test_restaurant_closed_after_preview(sessions, user):
    shown = ready(sessions, user)
    change(sessions, Restaurant, is_open=False)
    refused("RESTAURANT_CLOSED", place, sessions, user, shown.confirmation_id)
    untouched(sessions, user, shown.confirmation_id)
    change(sessions, Restaurant, is_open=True)  # the refusal rolled back, so the same id still works
    assert place(sessions, user, shown.confirmation_id).status == "placed"


def test_allergen_added_to_the_profile_after_preview(sessions, user):
    shown = ready(sessions, user, dish=DAIRY)
    change(sessions, User, allergens=["dairy"])
    refused("ALLERGEN_BLOCKED", place, sessions, user, shown.confirmation_id)
    untouched(sessions, user, shown.confirmation_id)


def test_diet_changed_after_preview(sessions, user):
    shown = ready(sessions, user)
    change(sessions, User, diet="unheard-of")  # blocks everything
    refused("DIET_BLOCKED", place, sessions, user, shown.confirmation_id)


def priced(sessions, user, price, quantity):
    run(sessions, lambda s: s.execute(update(Dish).where(Dish.id == PLAIN).values(price=price)))
    return ready(sessions, user, quantity=quantity)


def test_total_of_2000_needs_one_yes(sessions, user):
    shown = priced(sessions, user, 1000, 2)
    assert shown.total == 2000 and shown.needs_second_confirmation_reasons == []
    assert place(sessions, user, shown.confirmation_id).status == "placed"


def test_total_of_2001_needs_two(sessions, user):
    shown = priced(sessions, user, 667, 3)
    assert shown.total == 2001 and shown.needs_second_confirmation_reasons == ["ABOVE_2000"]
    cart_before = run(sessions, lambda s: s.get(Cart, user))

    first = place(sessions, user, shown.confirmation_id)
    assert first.status == "needs_second_confirmation" and first.order_id is None
    assert first.reasons == ["ABOVE_2000"] and first.total == 2001
    assert first.confirmation_id not in (None, shown.confirmation_id)
    # Committed, and the cart is as it was.
    old = run(sessions, lambda s: s.get(Confirmation, shown.confirmation_id))
    new = run(sessions, lambda s: s.get(Confirmation, first.confirmation_id))
    assert old.used_at is not None and new.used_at is None and new.stage == 2
    assert (new.cart_version, new.snapshot) == (old.cart_version, old.snapshot)
    assert run(sessions, lambda s: s.get(Cart, user)).version == cart_before.version
    assert order_count(sessions, user) == 0

    # The stage 1 id is spent: saying yes to it again orders nothing.
    spent = refused("CONFIRMATION_USED", place, sessions, user, shown.confirmation_id)
    assert "preview_order" in spent.message  # what to do next
    assert order_count(sessions, user) == 0

    second = place(sessions, user, first.confirmation_id)
    assert second.status == "placed" and second.order_id and order_count(sessions, user) == 1
    assert second.order_id in refused("CONFIRMATION_USED", place, sessions, user, first.confirmation_id).message


def test_second_yes_is_rechecked(sessions, user):
    shown = priced(sessions, user, 2001, 1)
    second_id = place(sessions, user, shown.confirmation_id).confirmation_id
    change(sessions, User, address="2 Other Road")
    refused("PREVIEW_OUTDATED", place, sessions, user, second_id)
    untouched(sessions, user, second_id)


@pytest.mark.parametrize("fields, reason", [
    ({"budget": 0}, "ABOVE_BUDGET"),
    ({"unknown_allergens": ["mustard"]}, "UNVERIFIED_ALLERGEN"),
])  # fmt: skip
def test_other_reasons_for_a_second_yes(sessions, fields, reason):
    user = make_user(sessions, **fields)
    shown = ready(sessions, user)
    assert shown.needs_second_confirmation_reasons == [reason]
    first = place(sessions, user, shown.confirmation_id)
    assert first.status == "needs_second_confirmation"
    assert place(sessions, user, first.confirmation_id).status == "placed"


@pytest.mark.parametrize("price, status", [(100, "placed"), (2001, "needs_second_confirmation")])
def test_two_simultaneous_calls_act_once(concurrent_sessions, price, status):
    """The loser must be told the id is used, not crash on a database constraint."""
    sessions = concurrent_sessions
    with sessions.begin() as session:
        original = session.get(Dish, PLAIN).price
        session.get(Dish, PLAIN).price = price
    try:
        for _ in range(5):
            user = make_user(sessions)
            shown = ready(sessions, user)
            results = at_once(*[lambda: place(sessions, user, shown.confirmation_id)] * 2)
            winners = [r for r in results if not isinstance(r, ServiceError)]
            assert [r.status for r in winners] == [status]
            assert [r.code for r in results if isinstance(r, ServiceError)] == ["CONFIRMATION_USED"]
            assert order_count(sessions, user) == (status == "placed")
            stage_2 = select(func.count()).select_from(Confirmation).where(
                Confirmation.user_id == user, Confirmation.stage == 2
            )
            assert run(sessions, lambda s: s.scalar(stage_2)) == (status != "placed")
    finally:
        with sessions.begin() as session:
            session.get(Dish, PLAIN).price = original


def test_a_dish_added_while_placing_is_not_lost(concurrent_sessions):
    """Another request adds a dish just before the confirmation is marked used.

    With the cart locked first, the add waits and lands in the new cart. Without the lock,
    the add succeeds and then its dish is thrown away with the old cart.
    """
    sessions = concurrent_sessions
    user = make_user(sessions)
    shown = ready(sessions, user)
    engine = sessions.kw["bind"]
    adds = []

    def add_in_the_middle(conn, cursor, statement, *_):
        if statement.lower().startswith("update confirmations") and not adds:
            adds.append(threading.Thread(target=run, args=(sessions, carts.add, user, DAIRY)))
            adds[0].start()
            adds[0].join(timeout=1)

    event.listen(engine, "before_cursor_execute", add_in_the_middle)
    try:
        result = place(sessions, user, shown.confirmation_id)
    finally:
        event.remove(engine, "before_cursor_execute", add_in_the_middle)
    assert adds, "place_order never marked the confirmation used"
    adds[0].join(timeout=15)
    assert result.status == "placed" and result.total == shown.total
    assert [i.dish_id for i in run(sessions, carts.view, user).items] == [DAIRY]


def test_over_mcp(app, eval_token, mcp_calls):
    token = eval_token()
    _, shown, extra = mcp_calls(
        token,
        [("add_to_cart", {"dish_id": PLAIN}), ("preview_order", {}), ("preview_order", {"address": "3 Elsewhere"})],
    )
    assert not shown.is_error and extra.is_error
    confirmation_id = shown.structured_content["confirmation_id"]
    placed, again = mcp_calls(token, [("place_order", {"confirmation_id": confirmation_id})] * 2)
    assert placed.structured_content["status"] == "placed"
    assert again.is_error and "CONFIRMATION_USED" in again.content[0].text
    assert placed.structured_content["order_id"] in again.content[0].text


def test_an_allergy_from_a_refused_preview_is_not_forgotten(eval_token, mcp_calls):
    _, first, retry, cart = mcp_calls(
        eval_token(),
        [
            ("add_to_cart", {"dish_id": DAIRY}),
            ("preview_order", {"avoid_allergens": ["dairy"]}),
            ("preview_order", {}),
            ("view_cart", {}),
        ],
    )
    for result in (first, retry):
        assert result.is_error and "ALLERGEN_BLOCKED" in result.content[0].text
    assert cart.structured_content["items"][0]["blocked_reason"] == "ALLERGEN_BLOCKED"
