"""The cart. Every write locks the cart row first, then checks, writes and bumps the version."""

from sqlalchemy import delete, select, update as sql_update

from twiggy import rules
from twiggy.db import upsert_insert, utcnow
from twiggy.errors import ServiceError
from twiggy.geo import distance_km, eta_minutes
from twiggy.models import Cart, CartItem, Conversation, Dish, GroupLink, GroupPick, Restaurant, User
from twiggy.schemas import CartLine, CartOut
from twiggy.services import catalogue

MAX_QUANTITY = 20
MAX_UNVERIFIED = 40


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
    """Add allergens to avoid to the cart. They stay until an order is placed or the user clears them."""
    allergens = rules.normalise_allergens([*cart.avoid_allergens, *extra])
    merged = sorted(allergens.known | allergens.unverified)
    # Only names we can't check are limited. One we can check must never be turned away.
    if len(allergens.unverified) > MAX_UNVERIFIED:
        raise ServiceError("TOO_MANY_ALLERGENS", f"A cart can remember {MAX_UNVERIFIED} unknown allergens at most.")
    if merged != cart.avoid_allergens:
        cart.avoid_allergens = merged
        cart.version += 1


def remember_allergens(sessions, user_id: int, extra: list[str] | None) -> None:
    """Save what the user said they avoid, in its own transaction, before acting on it.

    If the action is then refused and rolled back, the allergy stays. Otherwise an
    assistant could get past the refusal by retrying without mentioning it.
    """
    if extra:
        # The ones we can check first, so that too many unknown ones can't take them down too.
        known = sorted(rules.normalise_allergens(extra).known)
        for names in (known, extra):
            with sessions.begin() as session:
                merge_allergens(lock_cart(session, user_id), names)


def forget_allergens(session, user_id: int) -> CartOut:
    """Drop what was said in chat. The profile's allergens stay.

    Only the web app offers this, to the user. There is no tool for it, so an assistant
    can't clear an allergy to get past a refusal.
    """
    cart = lock_cart(session, user_id)
    if cart.avoid_allergens:
        cart.avoid_allergens = []
        cart.version += 1
    # Genie attaches what was said in a conversation to its tool calls, so clear it there too.
    session.execute(sql_update(Conversation).where(Conversation.user_id == user_id).values(avoid_allergens=[]))
    session.flush()
    return view(session, user_id)


def close_group(session, user_id: int) -> None:
    """Stop sharing the cart. Call with the cart locked. Who added what stays on the bill."""
    query = sql_update(GroupLink).where(GroupLink.user_id == user_id, GroupLink.closed_at.is_(None))
    session.execute(query.values(closed_at=utcnow()))


def _end_group(session, user_id: int) -> None:
    """Call with the cart locked, whenever its dishes all go: an old link must never come back
    to life, and friends' names aren't kept for longer than the cart they added to."""
    close_group(session, user_id)
    _forget_picks(session, user_id)


def _forget_picks(session, user_id: int, dish_id: str | None = None) -> None:
    links = select(GroupLink.token_hash).where(GroupLink.user_id == user_id)
    query = delete(GroupPick).where(GroupPick.token_hash.in_(links))
    session.execute(query if dish_id is None else query.where(GroupPick.dish_id == dish_id))


def empty_cart(session, cart: Cart) -> None:
    """After an order is placed: no dishes, and the allergies said for that order are done with."""
    session.execute(delete(CartItem).where(CartItem.user_id == cart.user_id))
    cart.restaurant_id = None
    cart.avoid_allergens = []
    cart.version += 1
    _end_group(session, cart.user_id)


def _closed(restaurant: Restaurant) -> ServiceError:
    return ServiceError("RESTAURANT_CLOSED", f"{restaurant.name} is closed and can't take orders.", 409)


def _dish_refusal(session, user: User, dish: Dish, restaurant: Restaurant) -> ServiceError | None:
    """Diet and allergens, counting the profile's and the cart's."""
    allergens = catalogue.allergens_for(session, user, [])
    reason = catalogue.blocked(dish, restaurant, user.diet, allergens)
    if reason is None:
        return None
    if reason == "ALLERGEN_BLOCKED":
        avoiding = ", ".join(sorted(allergens.known | allergens.unverified))
        why = f"isn't safe for this user, who avoids: {avoiding} (only they can change that, in the web app)"
    else:
        why = f"doesn't fit this user's diet ({user.diet})"
    return ServiceError(reason, f"{dish.name} {why}. get_menu shows which dishes are allowed.", 409)


def _problems(session, user: User, lines: list[tuple[CartItem, Dish]]) -> list[ServiceError]:
    if not lines:
        return []
    restaurant = session.get(Restaurant, lines[0][1].restaurant_id)
    problems = [] if restaurant.is_open else [_closed(restaurant)]
    if user.city and restaurant.city != user.city:
        message = f"{restaurant.name} is in {restaurant.city}, outside your delivery area."
        problems.append(ServiceError("OUT_OF_DELIVERY_AREA", message, 409))
    refusals = [_dish_refusal(session, user, dish, restaurant) for _, dish in lines]
    return problems + [r for r in refusals if r]


def cart_problems(session, user: User) -> list[ServiceError]:
    """Everything that stops the cart, as it stands now, from being ordered."""
    return _problems(session, user, cart_lines(session, user.id))


def cart_eta(session, user: User, restaurant: Restaurant, dishes: list[Dish]) -> int | None:
    """The slowest dish, plus the trip."""
    point = catalogue.user_point(session, user)
    if point is None:
        return None
    km = distance_km(point, (restaurant.lat, restaurant.lng))
    return eta_minutes(max(d.prep_minutes for d in dishes), km)


def view(session, user_id: int) -> CartOut:
    """The cart. Takes no lock, so it reads the dishes once and the restaurant from them:
    the cart row could be older or newer than the dishes."""
    user = session.get(User, user_id)
    allergens = catalogue.allergens_for(session, user, [])
    avoiding = sorted(allergens.known | allergens.unverified)
    lines = cart_lines(session, user_id)
    if not lines:
        return CartOut(items=[], total=0, avoiding=avoiding, warnings=[], eta_minutes=None)
    restaurant = session.get(Restaurant, lines[0][1].restaurant_id)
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
    warnings = [str(p) for p in _problems(session, user, lines)]
    warnings += catalogue.unverified_note(allergens)
    return CartOut(
        items=items,
        total=sum(i.line_total for i in items),
        avoiding=avoiding,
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
        _end_group(session, user_id)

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
        _forget_picks(session, user_id, dish_id)
        session.flush()
        if not cart_lines(session, user_id):
            cart.restaurant_id = None  # stated allergies stay: removing a blocked dish must not unblock it
            _end_group(session, user_id)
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
