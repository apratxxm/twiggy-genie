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


def _unverified_note(allergens: rules.Allergens) -> list[str]:
    if not allergens.unverified:
        return []
    names = ", ".join(sorted(allergens.unverified))
    return [f"Can't check for: {names}. Dishes are not filtered for this; ordering needs a second confirmation."]


def _user_point(session, user: User) -> tuple[float, float] | None:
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


def _blocked(dish: Dish, restaurant: Restaurant, diet: str, allergens: rules.Allergens) -> str | None:
    row = {
        "name": dish.name,
        "veg_type": dish.veg_type,
        "jain_friendly": dish.jain_friendly,
        "allergens": dish.allergens,
    }
    return rules.blocked_reason(row, restaurant.cuisine, diet, allergens)


def search(session, user_id: int, filters: SearchFilters) -> SearchResults:
    user = session.get(User, user_id)
    if not user.city:
        raise ServiceError("CITY_REQUIRED", "Set a city on the profile before searching.")
    allergens = allergens_for(session, user, filters.avoid_allergens)
    point = _user_point(session, user)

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
    words = (filters.query or "").lower().split()
    found: dict[str, tuple[Restaurant, float, list[DishOut]]] = {}
    for dish, restaurant in session.execute(query):
        if cuisine and restaurant.cuisine.lower() != cuisine:
            continue
        text = f"{dish.name} {restaurant.name} {restaurant.cuisine}".lower()
        if not all(word in text for word in words):
            continue
        if _blocked(dish, restaurant, user.diet, allergens):
            continue
        km = distance_km(point, (restaurant.lat, restaurant.lng))
        fields = _dish_fields(dish, km)
        if filters.max_eta_minutes is not None and fields["eta_minutes"] > filters.max_eta_minutes:
            continue
        found.setdefault(restaurant.id, (restaurant, km, []))[2].append(DishOut(**fields))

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
    return SearchResults(restaurants=hits, notes=_unverified_note(allergens))


def get_menu(session, user_id: int, restaurant_id: str) -> Menu:
    user = session.get(User, user_id)
    restaurant = session.get(Restaurant, restaurant_id)
    if restaurant is None:
        raise ServiceError("RESTAURANT_NOT_FOUND", "No restaurant has that id.", 404)
    allergens = allergens_for(session, user, [])
    point = _user_point(session, user)
    km = None if point is None else distance_km(point, (restaurant.lat, restaurant.lng))

    notes = _unverified_note(allergens)
    if not restaurant.is_open:
        notes.append("This restaurant is closed and can't take orders.")
    if user.city and restaurant.city != user.city:
        notes.append("This restaurant is outside your delivery area.")

    dishes = []
    for dish in session.scalars(select(Dish).where(Dish.restaurant_id == restaurant_id).order_by(Dish.id)):
        reason = _blocked(dish, restaurant, user.diet, allergens)
        dishes.append(MenuDish(**_dish_fields(dish, km), allowed=reason is None, blocked_reason=reason))
    return Menu(**_restaurant_fields(restaurant, km), dishes=dishes, notes=notes)
