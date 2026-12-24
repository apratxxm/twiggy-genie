"""Search and menus. Every dish shown here has been through rules.blocked_reason."""

from sqlalchemy import select

from twiggy import rules
from twiggy.errors import ServiceError
from twiggy.geo import city_centre, distance_km, eta_minutes
from twiggy.models import Cart, Dish, Restaurant, User
from twiggy.schemas import DishOut, Menu, MenuDish, RestaurantHit, SearchFilters, SearchResults

DISHES_PER_RESTAURANT = 5


def allergens_for(session, user: User, extra: list[str]) -> rules.Allergens:
    """Profile, cart and request allergens added together. Nothing can take one away."""
    cart = session.get(Cart, user.id)
    cart_allergens = cart.avoid_allergens if cart else []
    return rules.normalise_allergens([*user.allergens, *user.unknown_allergens, *cart_allergens, *extra])


def unverified_note(allergens: rules.Allergens) -> list[str]:
    if not allergens.unverified:
        return []
    names = ", ".join(sorted(allergens.unverified))
    return [f"Can't check for: {names}. Dishes are not filtered for this; ordering needs a second confirmation."]


def user_point(session, user: User) -> tuple[float, float] | None:
    if user.lat is not None and user.lng is not None:
        return (user.lat, user.lng)
    return city_centre(session, user.city) if user.city else None


def _restaurant_fields(restaurant: Restaurant, km: float | None) -> dict:
    """What we tell anyone about a restaurant. `description` is deliberately not here."""
    return {
        "restaurant_id": restaurant.id,
        "name": restaurant.name,
        "cuisine": restaurant.cuisine,
        "city": restaurant.city,
        "summary": f"{restaurant.cuisine} restaurant in {restaurant.city}",
        "rating": restaurant.rating,
        "price_band": restaurant.price_band,
        "open_hours": restaurant.open_hours,
        "is_open": restaurant.is_open,
        "distance_km": None if km is None else round(km, 1),
    }


def _dish_fields(dish: Dish, km: float | None) -> dict:
    return {
        "dish_id": dish.id,
        "name": dish.name,
        "price": dish.price,
        "veg_type": dish.veg_type,
        "jain_friendly": dish.jain_friendly,
        "spice_level": dish.spice_level,
        "allergens": dish.allergens,
        "rating": dish.rating,
        "eta_minutes": None if km is None else eta_minutes(dish.prep_minutes, km),
    }


def blocked(dish: Dish, restaurant: Restaurant, diet: str, allergens: rules.Allergens) -> str | None:
    row = {
        "name": dish.name,
        "veg_type": dish.veg_type,
        "jain_friendly": dish.jain_friendly,
        "allergens": dish.allergens,
    }
    return rules.blocked_reason(row, restaurant.cuisine, diet, allergens)


def _nothing_found(session, user: User, filters: SearchFilters, allergens: rules.Allergens, unsafe: int) -> str:
    """Why, and what to change, so that an assistant doesn't have to guess. `unsafe` counts
    the dishes that matched but that this user can't have."""
    if unsafe:
        avoiding = ", ".join(sorted(allergens.known | allergens.unverified)) or "nothing"
        return (
            f"{unsafe} dishes matched, but none fit this user (diet: {user.diet}, avoiding: {avoiding}). "
            "Tell them, and offer something else. Rewording the search won't help, and the profile's "
            "diet and allergies can't be waived for one order."
        )
    cuisines = sorted(session.scalars(select(Restaurant.cuisine).distinct()))
    if filters.cuisine and filters.cuisine.strip().lower() not in [c.lower() for c in cuisines]:
        return f"No such cuisine. Use one of: {', '.join(cuisines)}."
    used = filters.model_dump(exclude_defaults=True, exclude={"limit", "avoid_allergens"})
    if not used:
        return "No restaurant in this city is open."
    note = f"Nothing matched all of: {', '.join(used)}. Tell the user, or relax one of them."
    if filters.query:
        note += " query matches names only, so try one word like 'dosa', and use min_spice or max_price for the rest."
    return note


def _closed_note(session, city: str, words: list[str]) -> str | None:
    """Closed restaurants aren't in the results, so say so when the user named one. One word is
    not enough unless it is the whole name: "biryani" is a dish, not a restaurant."""
    names = session.scalars(select(Restaurant.name).where(Restaurant.city == city, ~Restaurant.is_open))
    closed = [
        name
        for name in sorted(set(names))
        if words and all(word in name.lower() for word in words) and (len(words) > 1 or len(name.split()) == 1)
    ]
    if not closed:
        return None
    return f"Closed now, so can't take orders: {', '.join(closed)}. Tell the user before suggesting another place."


def search(session, user_id: int, filters: SearchFilters) -> SearchResults:
    user = session.get(User, user_id)
    if not user.city:
        raise ServiceError("CITY_REQUIRED", "Set a city on the profile before searching.")
    if filters.min_spice is not None and filters.max_spice is not None and filters.min_spice > filters.max_spice:
        raise ServiceError("INVALID_ARGUMENT", "min_spice is above max_spice.")
    allergens = allergens_for(session, user, filters.avoid_allergens)
    point = user_point(session, user)

    query = (
        select(Dish, Restaurant)
        .join(Restaurant, Dish.restaurant_id == Restaurant.id)
        .where(Restaurant.city == user.city, Restaurant.is_open)
    )
    if filters.veg_only:
        query = query.where(Dish.veg_type == "veg")
    if filters.max_price is not None:
        query = query.where(Dish.price <= filters.max_price)
    if filters.min_rating is not None:
        query = query.where(Restaurant.rating >= filters.min_rating)
    if filters.min_spice is not None:
        query = query.where(Dish.spice_level >= filters.min_spice)
    if filters.max_spice is not None:
        query = query.where(Dish.spice_level <= filters.max_spice)

    cuisine = (filters.cuisine or "").strip().lower()
    # "dosas" should find "dosa".
    words = [w[:-1] if len(w) > 3 and w.endswith("s") else w for w in (filters.query or "").lower().split()]
    unsafe = 0
    matches: list[tuple[Restaurant, float, DishOut, bool]] = []
    for dish, restaurant in session.execute(query):
        if cuisine and restaurant.cuisine.lower() != cuisine:
            continue
        text = f"{dish.name} {restaurant.name} {restaurant.cuisine}".lower()
        if not all(word in text for word in words):
            continue
        if blocked(dish, restaurant, user.diet, allergens):
            unsafe += 1
            continue
        km = distance_km(point, (restaurant.lat, restaurant.lng))
        fields = _dish_fields(dish, km)
        if filters.max_eta_minutes is not None and fields["eta_minutes"] > filters.max_eta_minutes:
            continue
        matches.append((restaurant, km, DishOut(**fields), all(word in dish.name.lower() for word in words)))

    # "biryani" also matches every dish of a restaurant called Biryani Express. Dishes that are
    # biryanis win; the others are shown only when there are none, and the note says so.
    by_dish_name = any(named for *_, named in matches)
    found: dict[str, tuple[Restaurant, float, list[DishOut]]] = {}
    for restaurant, km, dish_out, named in matches:
        if named or not by_dish_name:
            found.setdefault(restaurant.id, (restaurant, km, []))[2].append(dish_out)

    # Best rated restaurants first, then nearest.
    ranked = sorted(found.values(), key=lambda hit: (-hit[0].rating, hit[1], hit[0].id))[: filters.limit]
    hits = [
        RestaurantHit(
            **_restaurant_fields(restaurant, km),
            matching_dish_count=len(dishes),
            dishes=sorted(dishes, key=lambda d: (-d.rating, d.price, d.dish_id))[:DISHES_PER_RESTAURANT],
        )
        for restaurant, km, dishes in ranked
    ]
    notes = unverified_note(allergens)
    closed = _closed_note(session, user.city, words)
    if closed:
        notes.append(closed)
    if not hits and (unsafe or not closed):
        notes.append(_nothing_found(session, user, filters, allergens, unsafe))
    elif hits and not by_dish_name:
        notes.append(f"No dish that fits is named '{filters.query}'. These match by restaurant name or cuisine.")
    return SearchResults(restaurants=hits, notes=notes)


def get_menu(session, user_id: int, restaurant_id: str) -> Menu:
    user = session.get(User, user_id)
    restaurant = session.get(Restaurant, restaurant_id)
    if restaurant is None:
        raise ServiceError("RESTAURANT_NOT_FOUND", "No restaurant has that id.", 404)
    allergens = allergens_for(session, user, [])
    point = user_point(session, user)
    km = None if point is None else distance_km(point, (restaurant.lat, restaurant.lng))

    notes = unverified_note(allergens)
    if not restaurant.is_open:
        notes.append("This restaurant is closed and can't take orders.")
    if user.city and restaurant.city != user.city:
        notes.append("This restaurant is outside your delivery area.")

    dishes = []
    for dish in session.scalars(select(Dish).where(Dish.restaurant_id == restaurant_id).order_by(Dish.id)):
        reason = blocked(dish, restaurant, user.diet, allergens)
        dishes.append(MenuDish(**_dish_fields(dish, km), allowed=reason is None, blocked_reason=reason))
    return Menu(**_restaurant_fields(restaurant, km), dishes=dishes, notes=notes)
