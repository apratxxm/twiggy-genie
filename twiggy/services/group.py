"""Group orders: a user shares a link, and friends add dishes to that user's cart.

cart_items stays the only record of what is ordered; a pick only says who added what. A friend
is shown dishes the host is allowed, and nothing else about the host. Every write locks the
host's cart first and touches the group tables second, and only the host can preview or place.
"""

import hashlib
import secrets
from datetime import timedelta

from sqlalchemy import func, select

from twiggy.db import utcnow
from twiggy.errors import ServiceError
from twiggy.models import Dish, GroupLink, GroupPick, Restaurant, User
from twiggy.schemas import GroupLinkOut, GroupState, GuestAdd, GuestDish, GuestMenu, GuestPick, HostPick
from twiggy.services import carts, catalogue

LINK_LIFETIME = timedelta(hours=2)
MAX_PICKS = 30


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def create(session, user_id: int) -> GroupLinkOut:
    """A new link for the cart's restaurant. Any earlier link stops working."""
    cart = carts.lock_cart(session, user_id)
    if not carts.cart_lines(session, user_id):
        raise ServiceError("CART_EMPTY", "Add a dish first, then share the cart.", 409)
    carts.close_group(session, user_id)
    token = secrets.token_urlsafe(16)  # 128 bit; returned this once
    expires_at = utcnow() + LINK_LIFETIME
    session.add(
        GroupLink(token_hash=_hash(token), user_id=user_id, restaurant_id=cart.restaurant_id, expires_at=expires_at)
    )
    return GroupLinkOut(token=token, expires_at=expires_at)


def close(session, user_id: int) -> None:
    carts.lock_cart(session, user_id)
    carts.close_group(session, user_id)


def _picks(session, *where) -> list[tuple[GroupPick, str]]:
    query = (
        select(GroupPick, Dish.name)
        .join(Dish, GroupPick.dish_id == Dish.id)
        .join(GroupLink, GroupPick.token_hash == GroupLink.token_hash)
        .where(*where)
        .order_by(GroupPick.id)
    )
    return [(pick, name) for pick, name in session.execute(query)]


def state(session, user_id: int) -> GroupState:
    """The host's view: is the cart shared, and who added what, through earlier links too."""
    link = session.scalar(select(GroupLink).where(GroupLink.user_id == user_id, GroupLink.closed_at.is_(None)))
    picks = [
        HostPick(dish_id=pick.dish_id, guest_name=pick.guest_name, quantity=pick.quantity)
        for pick, _ in _picks(session, GroupLink.user_id == user_id)
    ]
    if link is None:
        return GroupState(status="none", expires_at=None, picks=picks)
    status = "open" if link.expires_at > utcnow() else "expired"
    return GroupState(status=status, expires_at=link.expires_at, picks=picks)


def _live_link(session, token: str) -> GroupLink:
    """Unknown, closed and expired links are refused alike."""
    link = session.get(GroupLink, _hash(token), populate_existing=True)
    if link is None or link.closed_at is not None or link.expires_at <= utcnow():
        raise ServiceError("LINK_NOT_FOUND", "This link isn't open any more. Ask your friend for a new one.", 404)
    return link


def _unavailable() -> ServiceError:
    """One answer for every reason, so that a friend can't learn the host's diet or allergies."""
    return ServiceError("NOT_AVAILABLE", "That can't be added to this order. Try a smaller number or another dish.", 409)


def menu(session, token: str) -> GuestMenu:
    link = _live_link(session, token)
    restaurant = session.get(Restaurant, link.restaurant_id)
    host = session.get(User, link.user_id)
    allergens = catalogue.allergens_for(session, host, [])
    dishes = []
    if restaurant.is_open:
        query = select(Dish).where(Dish.restaurant_id == restaurant.id).order_by(Dish.id)
        dishes = [
            GuestDish(dish_id=d.id, name=d.name, price=d.price, veg_type=d.veg_type, allergens=d.allergens)
            for d in session.scalars(query)
            if not catalogue.blocked(d, restaurant, host.diet, allergens)
        ]
    picks = [
        GuestPick(guest_name=pick.guest_name, dish_name=name, quantity=pick.quantity)
        for pick, name in _picks(session, GroupPick.token_hash == link.token_hash)
    ]
    return GuestMenu(restaurant_name=restaurant.name, dishes=dishes, picks=picks)


def add(session, token: str, body: GuestAdd) -> GuestMenu:
    """Put a friend's dish in the host's cart. The cart's version goes up, so a preview
    the host has not yet said yes to can no longer be placed."""
    host_id = _live_link(session, token).user_id
    cart = carts.lock_cart(session, host_id)
    link = _live_link(session, token)  # again: it may have been closed while we waited for the lock
    dish = session.get(Dish, body.dish_id)
    if dish is None or not dish.restaurant_id == link.restaurant_id == cart.restaurant_id:
        raise _unavailable()
    count = session.scalar(select(func.count()).select_from(GroupPick).where(GroupPick.token_hash == link.token_hash))
    if count >= MAX_PICKS:
        raise ServiceError("LINK_FULL", f"This link has had its {MAX_PICKS} additions.", 409)
    try:
        carts.add(session, host_id, body.dish_id, body.quantity)  # the host's cart it returns is dropped
    except ServiceError:
        raise _unavailable() from None
    session.add(GroupPick(token_hash=link.token_hash, dish_id=body.dish_id, quantity=body.quantity, guest_name=body.name))
    session.flush()
    return menu(session, token)
