"""Orders, and the checkout helpers that write them."""

from datetime import timedelta

import pytest
from sqlalchemy import select, update

from twiggy.db import utcnow
from twiggy.errors import ServiceError
from twiggy.models import Cart, Order, User
from twiggy.services import carts, checkout, orders

from shop import PLAIN, make_user, run
from test_catalogue import DISHES


@pytest.fixture
def sessions(app):
    return app.state.sessions


def place(sessions, user):
    """An order made from the helpers, without the confirmation checks."""
    run(sessions, carts.add, user, PLAIN, 2)
    with sessions.begin() as session:
        person, cart = session.get(User, user), carts.lock_cart(session, user)
        assert checkout.recheck_cart(session, person, cart) == []
        snapshot = checkout.build_snapshot(session, person, cart)
        confirmation = checkout.new_confirmation(session, user, cart.version, snapshot)
        order = checkout.insert_order(session, person, confirmation)
        carts.empty_cart(session, cart)
        return order.id


def age(sessions, order_id, seconds):
    placed_at = utcnow() - timedelta(seconds=seconds)
    run(sessions, lambda s: s.execute(update(Order).where(Order.id == order_id).values(placed_at=placed_at)))


def test_helpers_write_the_order_and_empty_the_cart(sessions):
    user = make_user(sessions, budget=1)
    order_id = place(sessions, user)
    with sessions.begin() as session:
        order = session.get(Order, order_id)
        cart = session.get(Cart, user)
    assert order.total == 2 * DISHES[PLAIN]["price"]
    assert order.snapshot["reasons"] == ["ABOVE_BUDGET"]
    assert order.address["address"] == "1 Test Road" and order.eta_minutes >= DISHES[PLAIN]["prep_minutes"]
    assert run(sessions, carts.view, user).items == [] and cart.restaurant_id is None


def test_recheck_needs_items_and_an_address(sessions):
    user = make_user(sessions, address=None)
    with sessions.begin() as session:
        person, cart = session.get(User, user), carts.lock_cart(session, user)
        assert [p.code for p in checkout.recheck_cart(session, person, cart)] == ["CART_EMPTY"]
    run(sessions, carts.add, user, PLAIN)
    with sessions.begin() as session:
        problems = checkout.recheck_cart(session, session.get(User, user), session.get(Cart, user))
    assert [p.code for p in problems] == ["ADDRESS_REQUIRED"]


@pytest.mark.parametrize("seconds, status", [
    (0, "PLACED"), (21, "ACCEPTED"), (61, "PREPARING"), (151, "OUT_FOR_DELIVERY"), (271, "DELIVERED"),
])  # fmt: skip
def test_status_follows_the_clock(sessions, seconds, status):
    user = make_user(sessions)
    order_id = place(sessions, user)
    age(sessions, order_id, seconds)
    assert run(sessions, orders.track, user, order_id).status == status


def test_thresholds_are_configurable(sessions):
    user = make_user(sessions)
    order_id = place(sessions, user)
    assert run(sessions, orders.track, user, order_id, (0, 100, 200, 300)).status == "ACCEPTED"
    with pytest.raises(ServiceError, match="TOO_LATE_TO_CANCEL"):
        run(sessions, orders.cancel, user, order_id, (0, 0, 200, 300))


def test_cancel_only_before_preparing(sessions):
    user = make_user(sessions)
    early, late = place(sessions, user), place(sessions, user)
    age(sessions, early, 59)
    age(sessions, late, 60)
    assert run(sessions, orders.cancel, user, early).status == "CANCELLED"
    assert run(sessions, orders.cancel, user, early).status == "CANCELLED"
    with pytest.raises(ServiceError, match="TOO_LATE_TO_CANCEL"):
        run(sessions, orders.cancel, user, late)
    assert run(sessions, orders.track, user, late).status == "PREPARING"
    assert [o.order_id for o in run(sessions, orders.list_orders, user)] == [early, late]  # newest first


@pytest.mark.parametrize("function", [orders.track, orders.cancel])
def test_another_users_order_looks_missing(sessions, function):
    user, other = make_user(sessions), make_user(sessions)
    order_id = place(sessions, user)
    messages = []
    for wanted in (order_id, "no-such-order"):
        with pytest.raises(ServiceError) as error:
            run(sessions, function, other, wanted)
        messages.append((error.value.code, error.value.message, error.value.status))
    assert messages[0] == messages[1]
    assert run(sessions, orders.list_orders, other) == []
    with sessions.begin() as session:
        assert session.scalar(select(Order)).cancelled_at is None


def test_rest_and_mcp(client, app, eval_token, mcp_calls):
    client.post("/api/signup", json={"email": "a@example.com", "password": "long enough"})
    client.patch("/api/profile", json={"city": "Bengaluru", "address": "1 Test Road"})
    with app.state.sessions.begin() as session:
        web_user = session.scalar(select(User.id))
    order_id = place(app.state.sessions, web_user)
    assert [o["order_id"] for o in client.get("/api/orders").json()] == [order_id]
    assert client.get(f"/api/orders/{order_id}").json()["status"] == "PLACED"
    assert client.post(f"/api/orders/{order_id}/cancel").json()["status"] == "CANCELLED"
    assert client.get("/api/orders/nope").status_code == 404

    token = eval_token()
    with app.state.sessions.begin() as session:
        mine = session.scalars(select(User.id).order_by(User.id.desc())).first()
    order_id = place(app.state.sessions, mine)
    track, cancel, again, theirs = mcp_calls(
        token,
        [
            ("track_order", {"order_id": order_id}),
            ("cancel_order", {"order_id": order_id}),
            ("track_order", {"order_id": order_id}),
            ("track_order", {"order_id": client.get("/api/orders").json()[0]["order_id"]}),
        ],
    )
    assert mine != web_user
    assert track.structured_content["status"] == "PLACED"
    assert cancel.structured_content["status"] == again.structured_content["status"] == "CANCELLED"
    assert theirs.is_error and "ORDER_NOT_FOUND" in theirs.content[0].text
