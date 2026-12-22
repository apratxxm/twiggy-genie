"""The confirmation step: nothing is ordered without a preview the user agreed to.

Written by hand. Spec: docs/DESIGN.md, "Confirmation". Tests: tests/test_confirm.py.

Both functions run inside the caller's transaction. Returning commits it; raising
ServiceError(code, message, status) rolls all of it back. Don't commit here.

Useful pieces:
    carts.lock_cart, carts.merge_allergens, carts.empty_cart
    checkout.recheck_cart, checkout.build_snapshot, checkout.new_confirmation,
    checkout.preview_out, checkout.insert_order
    models: User, Confirmation, Order
"""

from twiggy.schemas import PlaceResult, Preview


def preview_order(session, user_id: int, avoid_allergens: list[str]) -> Preview:
    """Show what would be ordered and issue a confirmation id, valid for 10 minutes.

    1. Lock the user's cart row, before reading anything else.
    2. Merge `avoid_allergens` into the cart (this bumps the version if any are new).
    3. Recheck the cart against the rules. If there is a problem, raise the first one.
    4. Build the snapshot and store a stage 1 confirmation for the current cart version.
    5. Return the preview.
    """
    raise NotImplementedError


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
    raise NotImplementedError
