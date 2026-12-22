"""The cart. Every write locks the cart row first, then checks, writes and bumps the version."""

from sqlalchemy import delete, select

from twiggy import rules
from twiggy.db import upsert_insert
from twiggy.errors import ServiceError
from twiggy.geo import distance_km, eta_minutes
from twiggy.models import Cart, CartItem, Dish, Restaurant, User
from twiggy.schemas import CartLine, CartOut
from twiggy.services import catalogue

MAX_QUANTITY = 20


def lock_cart(session, user_id: int) -> Cart:
    """Create the cart row if needed and hold it until the transaction ends.

    Call this before reading anything you will decide on. The upsert is a write, so on
    SQLite it takes the write lock; on Postgres FOR UPDATE locks the row.
    """
    insert = upsert_insert(session, Cart).values(user_id=user_id, version=0, avoid_allergens=[])
    session.execute(insert.on_conflict_do_update(index_elements=["user_id"], set_={"version": Cart.version}))
    return session.get(Cart, user_id, with_for_update=True, populate_existing=True)


def cart_lines(session, user_id: int) -> list[tuple[CartItem, Dish]]:
    query = (
        select(CartItem, Dish)
        .join(Dish, CartItem.dish_id == Dish.id)
        .where(CartItem.user_id == user_id)
        .order_by(CartItem.dish_id)
    )
    return [(item, dish) for item, dish in session.execute(query)]


def merge_allergens(cart: Cart, extra: list[str]) -> None:
    """Add allergens to avoid to the cart. Nothing here can remove one."""
    allergens = rules.normalise_allergens([*cart.avoid_allergens, *extra])
    merged = sorted(allergens.known | allergens.unverified)
    if merged != cart.avoid_allergens:
        cart.avoid_allergens = merged
        cart.version += 1


def remember_allergens(sessions, user_id: int, extra: list[str] | None) -> None:
    """Save what the user said they avoid, in its own transaction, before acting on it.

    If the action is then refused and rolled back, the allergy stays. Otherwise an
    assistant could get past the refusal by retrying without mentioning it.
    """
    if extra:
        with sessions.begin() as session:
            merge_allergens(lock_cart(session, user_id), extra)


def empty_cart(session, cart: Cart) -> None:
    session.execute(delete(CartItem).where(CartItem.user_id == cart.user_id))
    cart.restaurant_id = None
    cart.avoid_allergens = []
    cart.version += 1


def _closed(restaurant: Restaurant) -> ServiceError:
    return ServiceError("RESTAURANT_CLOSED", f"{restaurant.name} is closed and can't take orders.", 409)


def _dish_refusal(session, user: User, dish: Dish, restaurant: Restaurant) -> ServiceError | None:
    """Diet and allergens, counting the profile's and the cart's."""
    allergens = catalogue.allergens_for(session, user, [])
    reason = catalogue.blocked(dish, restaurant, user.diet, allergens)
    if reason is None:
        return None
    what = "has an allergen you avoid" if reason == "ALLERGEN_BLOCKED" else "doesn't fit your diet"
    return ServiceError(reason, f"{dish.name} {what}.", 409)


def cart_problems(session, user: User, cart: Cart) -> list[ServiceError]:
    """Everything that stops the cart, as it stands now, from being ordered."""
    lines = cart_lines(session, user.id)
    if not lines:
        return []
    restaurant = session.get(Restaurant, cart.restaurant_id)
    problems = [] if restaurant.is_open else [_closed(restaurant)]
    if user.city and restaurant.city != user.city:
        message = f"{restaurant.name} is in {restaurant.city}, outside your delivery area."
        problems.append(ServiceError("OUT_OF_DELIVERY_AREA", message, 409))
    refusals = [_dish_refusal(session, user, dish, restaurant) for _, dish in lines]
    return problems + [r for r in refusals if r]


def cart_eta(session, user: User, restaurant: Restaurant, dishes: list[Dish]) -> int | None:
    """The slowest dish, plus the trip."""
    point = catalogue.user_point(session, user)
    if point is None:
        return None
    km = distance_km(point, (restaurant.lat, restaurant.lng))
    return eta_minutes(max(d.prep_minutes for d in dishes), km)


def view(session, user_id: int) -> CartOut:
    user = session.get(User, user_id)
    cart = session.get(Cart, user_id)
    lines = cart_lines(session, user_id)
    if not lines:
        return CartOut(items=[], total=0, warnings=[], eta_minutes=None)
    restaurant = session.get(Restaurant, cart.restaurant_id)
    items = []
    for item, dish in lines:
        refusal = _dish_refusal(session, user, dish, restaurant)
        items.append(
            CartLine(
                dish_id=dish.id,
                name=dish.name,
                restaurant_name=restaurant.name,
                price=dish.price,
                quantity=item.quantity,
                line_total=dish.price * item.quantity,
                blocked_reason=refusal.code if refusal else None,
            )
        )
    warnings = [str(p) for p in cart_problems(session, user, cart)]
    warnings += catalogue.unverified_note(catalogue.allergens_for(session, user, []))
    return CartOut(
        items=items,
        total=sum(i.line_total for i in items),
        warnings=warnings,
        eta_minutes=cart_eta(session, user, restaurant, [dish for _, dish in lines]),
    )


def _check_quantity(quantity: int, lowest: int) -> None:
    if not lowest <= quantity <= MAX_QUANTITY:
        raise ServiceError("INVALID_QUANTITY", f"Quantity must be {lowest} to {MAX_QUANTITY} per dish.")


def add(
    session, user_id: int, dish_id: str, quantity: int = 1, avoid_allergens: list[str] = (), replace_cart: bool = False
) -> CartOut:
    cart = lock_cart(session, user_id)
    _check_quantity(quantity, 1)
    dish = session.get(Dish, dish_id)
    if dish is None:
        raise ServiceError("DISH_NOT_FOUND", "No dish has that id.", 404)
    restaurant = session.get(Restaurant, dish.restaurant_id)
    if not restaurant.is_open:
        raise _closed(restaurant)
    merge_allergens(cart, list(avoid_allergens))
    refusal = _dish_refusal(session, session.get(User, user_id), dish, restaurant)
    if refusal:
        raise refusal

    if cart.restaurant_id not in (None, restaurant.id):
        if not replace_cart:
            message = "The cart has dishes from another restaurant. Set replace_cart to start over."
            raise ServiceError("DIFFERENT_RESTAURANT", message, 409)
        session.execute(delete(CartItem).where(CartItem.user_id == user_id))

    item = session.get(CartItem, (user_id, dish_id))
    if item is None:
        session.add(CartItem(user_id=user_id, dish_id=dish_id, quantity=quantity))
    else:
        _check_quantity(item.quantity + quantity, 1)
        item.quantity += quantity
    cart.restaurant_id = restaurant.id
    cart.version += 1
    session.flush()
    return view(session, user_id)


def update(session, user_id: int, dish_id: str, quantity: int) -> CartOut:
    """Set a quantity. 0 removes the dish, which is always allowed."""
    cart = lock_cart(session, user_id)
    _check_quantity(quantity, 0)
    item = session.get(CartItem, (user_id, dish_id))
    if item is None:
        raise ServiceError("NOT_IN_CART", "That dish isn't in the cart.", 404)

    if quantity == 0:
        session.delete(item)
        session.flush()
        if not cart_lines(session, user_id):
            empty_cart(session, cart)
        else:
            cart.version += 1
    else:
        dish = session.get(Dish, dish_id)
        restaurant = session.get(Restaurant, dish.restaurant_id)
        if not restaurant.is_open:
            raise _closed(restaurant)
        refusal = _dish_refusal(session, session.get(User, user_id), dish, restaurant)
        if refusal:
            raise refusal
        item.quantity = quantity
        cart.version += 1
    session.flush()
    return view(session, user_id)
