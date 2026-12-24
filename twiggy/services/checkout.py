"""The building blocks of preview_order and place_order. twiggy/confirm.py puts them in order.

None of these commits. The caller's transaction does, or rolls everything back on an error.
"""

import secrets
from datetime import timedelta

from twiggy import rules
from twiggy.db import utcnow
from twiggy.errors import ServiceError
from twiggy.models import Cart, Confirmation, Dish, Order, Restaurant, User
from twiggy.schemas import Preview
from twiggy.services import carts, catalogue

CONFIRMATION_LIFETIME = timedelta(minutes=10)


def recheck_cart(session, user: User) -> list[ServiceError]:
    """Why this cart can't be ordered right now. Empty means it can."""
    if not carts.cart_lines(session, user.id):
        return [ServiceError("CART_EMPTY", "The cart is empty. Add a dish to it first.", 409)]
    problems = carts.cart_problems(session, user)
    if not user.city:
        problems.append(ServiceError("CITY_REQUIRED", "Set a city on the profile before ordering.", 409))
    if not user.address:
        problems.append(ServiceError("ADDRESS_REQUIRED", "Set an address on the profile before ordering.", 409))
    return problems


def second_reasons(session, user: User, total: int) -> list[str]:
    """Why this order needs a second yes, as rules.py decides it."""
    allergens = catalogue.allergens_for(session, user, [])
    return rules.second_confirmation_reasons(total, user.budget, allergens)


def build_snapshot(session, user: User, cart: Cart) -> dict:
    """What the user is shown and agrees to. Two snapshots are equal only if nothing in it changed."""
    items = [
        {"dish_id": dish.id, "name": dish.name, "price": dish.price, "quantity": item.quantity}
        for item, dish in carts.cart_lines(session, user.id)
    ]
    total = sum(i["price"] * i["quantity"] for i in items)
    lat, lng = catalogue.user_point(session, user) or (None, None)
    return {
        "restaurant_id": cart.restaurant_id,
        "items": items,
        "total": total,
        "address": user.address,
        "city": user.city,
        "lat": lat,
        "lng": lng,
        "budget": user.budget,
        "reasons": second_reasons(session, user, total),
        "unverified_allergens": sorted(catalogue.allergens_for(session, user, []).unverified),
    }


def new_confirmation(session, user_id: int, cart_version: int, snapshot: dict, stage: int = 1) -> Confirmation:
    confirmation = Confirmation(
        id=secrets.token_hex(16),
        user_id=user_id,
        cart_version=cart_version,
        snapshot=snapshot,
        total=snapshot["total"],
        stage=stage,
        expires_at=utcnow() + CONFIRMATION_LIFETIME,
    )
    session.add(confirmation)
    session.flush()
    return confirmation


def preview_out(session, confirmation: Confirmation) -> Preview:
    """What preview_order returns: the cart as it is now, plus the confirmation."""
    return Preview(
        **carts.view(session, confirmation.user_id).model_dump(),
        address=confirmation.snapshot["address"],
        confirmation_id=confirmation.id,
        expires_at=confirmation.expires_at,
        needs_second_confirmation_reasons=confirmation.snapshot["reasons"],
    )


def insert_order(session, user: User, confirmation: Confirmation) -> Order:
    """Write the order from the agreed snapshot. Call before emptying the cart."""
    snapshot = confirmation.snapshot
    restaurant = session.get(Restaurant, snapshot["restaurant_id"])
    dishes = [session.get(Dish, i["dish_id"]) for i in snapshot["items"]]
    order = Order(
        id=secrets.token_hex(8),
        confirmation_id=confirmation.id,
        user_id=user.id,
        restaurant_id=restaurant.id,
        snapshot=snapshot,
        total=snapshot["total"],
        address={key: snapshot[key] for key in ("address", "city", "lat", "lng")},
        eta_minutes=carts.cart_eta(session, user, restaurant, dishes),
    )
    session.add(order)
    session.flush()
    return order
