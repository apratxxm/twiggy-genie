"""Orders after they are placed. The status is worked out from the time, not stored."""

from datetime import timedelta

from sqlalchemy import select, update

from twiggy.db import utcnow
from twiggy.errors import ServiceError
from twiggy.models import Order, Restaurant
from twiggy.schemas import OrderStatus, OrderSummary
from twiggy.services import carts

# Seconds after placing at which each status starts.
STATUSES = ("ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED")
DEFAULT_THRESHOLDS = (20, 60, 150, 270)


def status_of(order: Order, thresholds: tuple[int, ...]) -> str:
    if order.cancelled_at:
        return "CANCELLED"
    age = (utcnow() - order.placed_at).total_seconds()
    status = "PLACED"
    for name, start in zip(STATUSES, thresholds):
        if age >= start:
            status = name
    return status


def _find(session, user_id: int, order_id: str) -> Order:
    """Someone else's order looks exactly like one that doesn't exist."""
    order = session.scalar(select(Order).where(Order.id == order_id, Order.user_id == user_id))
    if order is None:
        raise ServiceError("ORDER_NOT_FOUND", "You have no order with that id.", 404)
    return order


def _status_out(order: Order, thresholds) -> OrderStatus:
    return OrderStatus(order_id=order.id, status=status_of(order, thresholds), eta_minutes=order.eta_minutes)


def track(session, user_id: int, order_id: str, thresholds=DEFAULT_THRESHOLDS) -> OrderStatus:
    return _status_out(_find(session, user_id, order_id), thresholds)


def cancel(session, user_id: int, order_id: str, thresholds=DEFAULT_THRESHOLDS) -> OrderStatus:
    """Only before PREPARING. Cancelling a cancelled order just says it is cancelled."""
    preparing = timedelta(seconds=thresholds[STATUSES.index("PREPARING")])
    # One conditional update, so the check and the write can't be split by another request.
    session.execute(
        update(Order)
        .where(
            Order.id == order_id,
            Order.user_id == user_id,
            Order.cancelled_at.is_(None),
            Order.placed_at > utcnow() - preparing,
        )
        .values(cancelled_at=utcnow())
        .execution_options(synchronize_session=False)
    )
    order = _find(session, user_id, order_id)
    if order.cancelled_at is None:
        raise ServiceError("TOO_LATE_TO_CANCEL", "The kitchen has started on this order.", 409)
    return _status_out(order, thresholds)


def snapshot(session, user_id: int, order_id: str, thresholds=DEFAULT_THRESHOLDS) -> dict:
    """An order's status and total, as the chat and the events stream send them."""
    order = _find(session, user_id, order_id)
    return {**_status_out(order, thresholds).model_dump(), "total": order.total}


def find_by_confirmation(session, user_id: int, confirmation_id: str) -> str | None:
    """The id of the order this confirmation placed, if it placed one. Changes nothing.

    Locks the cart row first, so that a place_order still running finishes before we look.
    """
    carts.lock_cart(session, user_id)
    query = select(Order.id).where(Order.confirmation_id == confirmation_id, Order.user_id == user_id)
    return session.scalar(query)


def recent_dish_names(session, user_id: int, limit: int = 5) -> list[list[str]]:
    """The dish names in the user's last few orders, newest first."""
    query = select(Order).where(Order.user_id == user_id).order_by(Order.placed_at.desc()).limit(limit)
    return [[item["name"] for item in order.snapshot["items"]] for order in session.scalars(query)]


def list_orders(session, user_id: int, thresholds=DEFAULT_THRESHOLDS) -> list[OrderSummary]:
    query = (
        select(Order, Restaurant.name)
        .join(Restaurant, Order.restaurant_id == Restaurant.id)
        .where(Order.user_id == user_id)
        .order_by(Order.placed_at.desc())
    )
    return [
        OrderSummary(
            **_status_out(order, thresholds).model_dump(),
            restaurant_name=name,
            total=order.total,
            placed_at=order.placed_at,
        )
        for order, name in session.execute(query)
    ]
