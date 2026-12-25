"""The confirmation card and the sentences code writes. The model has no part in them."""

from datetime import timedelta

from twiggy.db import utcnow
from twiggy.services.checkout import CONFIRMATION_LIFETIME

REASONS = {
    "ABOVE_2000": "it is above ₹2000",
    "ABOVE_BUDGET": "it is above your budget",
    "UNVERIFIED_ALLERGEN": "one of your allergies can't be checked",
}
NOT_ORDERED = "Not ordered. Your cart is still here."
NOTHING_NEW = "There was nothing new to confirm. If a card is shown, look at it and answer again."
NO_ANSWER = "I couldn't find an answer to that. Try a dish, a cuisine or a budget."
NOTHING_ADDED = "To be clear, I haven't added or ordered anything in this reply."
QUESTION = "What would you like? A dish or cuisine, a budget, or how soon you need it."
# Why a yes didn't order, when the fix is a fresh preview.
STALE = {
    "CONFIRMATION_EXPIRED": "That preview expired, so nothing was ordered. Here is a fresh one.",
    "CART_CHANGED": "Your cart changed since that preview, so nothing was ordered. Here is the cart now.",
    "PREVIEW_OUTDATED": "Something changed since that preview, so nothing was ordered. Here it is again.",
    "CONFIRMATION_USED": "That confirmation was already used. Here is a fresh preview to check.",
}


def _question(kind: str, total: int, cap: int | None, reasons: list[str]) -> str:
    why = " and ".join(REASONS.get(reason, reason) for reason in reasons)
    if kind == "price_cap":
        return f"This is ₹{total}, above your ₹{cap}. Continue?"
    if kind == "second":
        return f"Please confirm once more: {why or 'this order needs a second yes'}. Place this ₹{total} order?"
    return f"Place this order for ₹{total}?" + (f" Note that {why}." if why else "")


# A card's turn is the one that showed it, set when that turn ends. Until then no yes can match it.
NOT_SHOWN = -1


def _card(kind: str, confirmation_id: str, total: int, cap, reasons, preview, expires_at: str) -> dict:
    return {
        "turn": NOT_SHOWN,
        "kind": kind,
        "question": _question(kind, total, cap, reasons),
        "confirmation_id": confirmation_id,
        "reasons": reasons,
        "total": total,
        "cap": cap,
        "preview": preview,
        "expires_at": expires_at,
        "placing": False,
    }


def from_preview(preview: dict, cap: int | None) -> dict:
    kind = "price_cap" if cap is not None and preview["total"] > cap else "order"
    reasons = preview["needs_second_confirmation_reasons"]
    expires_at = preview["expires_at"].replace("Z", "+00:00")
    return _card(kind, preview["confirmation_id"], preview["total"], cap, reasons, preview, expires_at)


def after_price_yes(card: dict) -> dict:
    """The user accepted the price, which becomes the cap. Now the normal card."""
    return _card("order", card["confirmation_id"], card["total"], card["total"], card["reasons"],
                 card["preview"], card["expires_at"])  # fmt: skip


def second(card: dict, result: dict) -> dict:
    expires_at = (utcnow() + timedelta(seconds=CONFIRMATION_LIFETIME.total_seconds())).isoformat()
    preview = card["preview"] and {
        **card["preview"], "confirmation_id": result["confirmation_id"], "expires_at": expires_at
    }  # fmt: skip
    return _card("second", result["confirmation_id"], result["total"], card["cap"], result["reasons"],
                 preview, expires_at)  # fmt: skip
