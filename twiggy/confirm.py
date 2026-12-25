"""The confirmation step: nothing is ordered without a preview the user agreed to.

Spec: docs/DESIGN.md, "Confirmation". Tests: tests/test_confirm.py.

Both functions run inside the caller's transaction. Returning commits it; raising
ServiceError(code, message, status) rolls all of it back. Don't commit here.

Useful pieces:
    carts.lock_cart, carts.merge_allergens, carts.empty_cart
    checkout.recheck_cart, checkout.build_snapshot, checkout.new_confirmation,
    checkout.preview_out, checkout.insert_order
    models: User, Confirmation, Order
"""

from sqlalchemy import select, update

from twiggy.db import utcnow
from twiggy.errors import ServiceError
from twiggy.models import Confirmation, Order, User
from twiggy.schemas import PlaceResult, Preview
from twiggy.services import carts, checkout


def preview_order(session, user_id: int, avoid_allergens: list[str]) -> Preview:
    """Show what would be ordered and issue a confirmation id, valid for 10 minutes.

    1. Lock the user's cart row, before reading anything else.
    2. Merge `avoid_allergens` into the cart (this bumps the version if any are new).
    3. Recheck the cart against the rules. If there is a problem, raise the first one.
    4. Build the snapshot and store a stage 1 confirmation for the current cart version.
    5. Return the preview.
    """
    cart = carts.lock_cart(session, user_id)
    carts.merge_allergens(cart, avoid_allergens)
    user = session.get(User, user_id)
    _refuse_problems(session, user)
    snapshot = checkout.build_snapshot(session, user, cart)
    confirmation = checkout.new_confirmation(session, user_id, cart.version, snapshot)
    return checkout.preview_out(session, confirmation)


def _refuse_problems(session, user: User) -> None:
    problems = checkout.recheck_cart(session, user)
    if problems:
        raise problems[0]


def place_order(session, user_id: int, confirmation_id: str) -> PlaceResult:
    """Place the order that was previewed, at most once.

    First lock the user's cart row, before reading anything else. Then:

    1. Load the confirmation. Missing, or another user's: CONFIRMATION_NOT_FOUND (404),
       with the same message for both. If an order already exists for this confirmation:
       CONFIRMATION_USED (409), with that order_id in the message, so that a retry after
       a lost response doesn't order twice.
       A used id with no order was spent on the first of two yeses: CONFIRMATION_USED (409),
       telling the assistant to call preview_order again. Don't claim nothing was ordered.
    2. Refuse, with status 409, if it is expired
       (CONFIRMATION_EXPIRED), or its cart version isn't the current one (CART_CHANGED).
    3. Recheck the cart against the rules and raise the first problem (its own code:
       closed, diet, allergen, city, ...). Then build a fresh snapshot: if it differs from
       the stored one (price, address, budget, unverified allergens, ...): PREVIEW_OUTDATED (409),
       asking for a new preview.
    4. Mark it used with one conditional UPDATE: only if still unused and unexpired.
       No row updated means refuse: CONFIRMATION_USED.
    5. If the snapshot has second-confirmation reasons and this is stage 1: issue a stage 2
       confirmation for the same cart version and snapshot, and RETURN (so it commits)
       status "needs_second_confirmation" with the new confirmation_id, reasons and total.
       The cart stays as it is.
    6. Otherwise insert the order, empty the cart (which bumps the version) and return
       status "placed" with order_id, reasons and total.
    """
    cart = carts.lock_cart(session, user_id)

    # 1. Is it theirs, and has it been spent?
    confirmation = session.get(Confirmation, confirmation_id)
    if confirmation is None or confirmation.user_id != user_id:
        raise ServiceError("CONFIRMATION_NOT_FOUND", "No such confirmation. Call preview_order to get one.", 404)
    order_id = session.scalar(select(Order.id).where(Order.confirmation_id == confirmation_id))
    if order_id:
        raise ServiceError("CONFIRMATION_USED", f"This was already ordered: order_id {order_id}.", 409)
    if confirmation.used_at is not None:
        raise _spent()

    # 2. Is it still about this cart?
    if confirmation.expires_at <= utcnow():
        raise ServiceError("CONFIRMATION_EXPIRED", "This preview has expired. Call preview_order again.", 409)
    if confirmation.cart_version != cart.version:
        raise ServiceError("CART_CHANGED", "The cart changed after this preview. Call preview_order again.", 409)

    # 3. Do the rules still allow it, and is it still exactly what the user saw?
    user = session.get(User, user_id)
    _refuse_problems(session, user)
    if checkout.build_snapshot(session, user, cart) != confirmation.snapshot:
        raise ServiceError(
            "PREVIEW_OUTDATED",
            "Something in the order changed after this preview, such as a price or the address. "
            "Call preview_order again and show the user the new one.",
            409,
        )

    # 4. Spend it. The database decides who wins, even if two requests got this far.
    now = utcnow()
    spent = session.execute(
        update(Confirmation)
        .where(Confirmation.id == confirmation_id, Confirmation.used_at.is_(None), Confirmation.expires_at > now)
        .values(used_at=now)
        .execution_options(synchronize_session=False)
    )
    if spent.rowcount != 1:
        raise _spent()

    # 5. The first of two yeses: hand out the second id and leave the cart alone.
    reasons = confirmation.snapshot["reasons"]
    if reasons and confirmation.stage == 1:
        second = checkout.new_confirmation(session, user_id, cart.version, confirmation.snapshot, stage=2)
        return PlaceResult(
            status="needs_second_confirmation", confirmation_id=second.id, reasons=reasons, total=second.total
        )

    # 6. Order it.
    order = checkout.insert_order(session, user, confirmation)
    carts.empty_cart(session, cart)
    return PlaceResult(status="placed", order_id=order.id, reasons=reasons, total=order.total)


def _spent() -> ServiceError:
    return ServiceError(
        "CONFIRMATION_USED", "This confirmation id was already used. Call preview_order again for a new one.", 409
    )
