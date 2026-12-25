"""Search and menus. Every dish shown here has been through rules.blocked_reason."""

import re

from sqlalchemy import select

from twiggy import rules
from twiggy.errors import ServiceError
from twiggy.geo import city_centre, distance_km, eta_minutes
from twiggy.models import Cart, Dish, Restaurant, User
from twiggy.schemas import DishOut, Menu, MenuDish, RestaurantHit, SearchFilters, SearchResults

DISHES_PER_RESTAURANT = 5
SPICY = 3  # of 5, as the tool description says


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


def singular(word: str) -> str:
    """"dosas" should find "dosa"."""
    return word[:-1] if len(word) > 3 and word.endswith("s") else word


def _words(query: str | None) -> list[str]:
    """The words to look for."""
    return [singular(word) for word in (query or "").lower().split()]


def named_words(query: str) -> list[str]:
    """The words of a query that name something, as search looks for them. None after a "not"."""
    if _TURNS_AROUND.search(query):
        return []
    words = [word for word in re.findall(r"[^\W_]+", query.lower()) if word not in _NOT_A_NAME | _READ_AS_FILTERS]
    return [singular(word) for word in words]


def _cheapest(session, user: User, filters: SearchFilters, allergens: rules.Allergens, jain: bool) -> int | None:
    """The lowest price of any dish here that this user can have."""
    rows = select(Dish, Restaurant).join(Restaurant).where(Restaurant.city == user.city, Restaurant.is_open)
    if filters.veg_only or jain:
        rows = rows.where(Dish.veg_type == "veg")
    if jain:
        rows = rows.where(Dish.jain_friendly)
    allowed = (d.price for d, r in session.execute(rows) if not blocked(d, r, user.diet, allergens))
    return min(allowed, default=None)


def _nothing_found(session, user: User, filters: SearchFilters, allergens: rules.Allergens, unsafe: int, jain: bool) -> str:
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
    open_here = select(Restaurant.cuisine).where(Restaurant.city == user.city, Restaurant.is_open).distinct()
    here = sorted(session.scalars(open_here))
    if filters.cuisine and here and filters.cuisine.strip().lower() not in [c.lower() for c in here]:
        return (
            f"No open restaurant in {user.city} is a {filters.cuisine.strip()} one, whatever the other filters. "
            f"Tell the user. Cuisines here: {', '.join(here)}. A dish may still be sold elsewhere: search its name "
            "once without cuisine."
        )
    if filters.query:
        words = _words(filters.query)
        named = select(Dish.name, Restaurant.name, Restaurant.cuisine).join(Restaurant)
        rows = session.execute(named.where(Restaurant.city == user.city, Restaurant.is_open).distinct()).all()
        # "South Indian", "Sweet House 6" and "Sweet House 6 salad" are sold, whatever the filters say.
        sold = any(all(word in " ".join(row).lower() for word in words) for row in rows)
        dishes = " | ".join({dish for dish, _, _ in rows}).lower()
        missing = [] if sold else [word for word in words if word not in dishes]
        if missing:
            left = [word for word in words if word not in missing]
            note = f"No dish in {user.city} has {' or '.join(map(repr, missing))} in its name, at any price. "
            if left:
                note += f"You can search for {' '.join(left)!r} instead. "
            return note + (
                "query matches names only: use min_spice or max_price for the rest. "
                f"Tell the user if what they want isn't sold. Cuisines here: {', '.join(here)}."
            )
    used = filters.model_dump(exclude_defaults=True, exclude={"limit", "avoid_allergens"})
    used = [*used, *(["jain"] if jain else [])]
    if not used:
        return "No restaurant in this city is open."
    note = f"Nothing matched all of: {', '.join(used)}. Tell the user, or relax one of them."
    if filters.query:
        note += " query matches names only, so try one word like 'dosa', and use min_spice or max_price for the rest."
    if filters.max_price is not None:
        cheapest = _cheapest(session, user, filters, allergens, jain)
        if cheapest is not None and cheapest > filters.max_price:
            note += f" The cheapest dish this user can have here is ₹{cheapest}, so no search under that will find any."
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


# Words that say when or how, not what. No dish, restaurant or cuisine needs them to be found.
_NOT_A_NAME = frozenset(
    "a an the some any of for in with and or to my me i want please order get find show something anything "
    "nice good great best tasty light food foods dish dishes meal meals item items option options "
    "cheap cheapest quick fast fresh delicious yummy filling popular "
    "khana kuch breakfast lunch dinner supper brunch snack snacks today tonight now".split()
)
_READ_AS_FILTERS = frozenset(("spicy", "vegetarian", "jain"))  # by _read_query, below
_TURNS_AROUND = re.compile(r"\b(?:no|not|non\w*|never|without|less|low|free|except|but|avoid|dont|nahi|nahin|na|mat|bina|kam|mild\w*|medium)\b|n[’']t\b", re.IGNORECASE)


def _read_query(filters: SearchFilters) -> tuple[SearchFilters, bool, list[str]]:
    """Assistants put "spicy lunch" in the query, which only matches names. Turn the words that
    are really filters into filters, and drop the ones that name nothing. Returns the filters,
    whether dishes must be Jain, and notes on what was done.

    "not spicy" must not become "spicy", so a query with a word like "not" is left as it is."""
    words = (filters.query or "").lower().replace(",", " ").split()
    if not words or _TURNS_AROUND.search(filters.query):
        return filters, False, []
    changes, notes, jain = {}, [], False
    if "spicy" in words:
        if filters.min_spice is None and filters.max_spice is None:
            changes["min_spice"] = SPICY
            notes.append(f"Read 'spicy' as min_spice {SPICY}.")
        words = [word for word in words if word != "spicy"]
    if "vegetarian" in words:
        changes["veg_only"] = True
        notes.append("Read 'vegetarian' as veg_only.")
        words.remove("vegetarian")
    if "jain" in words:
        jain = True
        notes.append("Showing only Jain-friendly dishes.")
        words.remove("jain")
    dropped = [word for word in words if word in _NOT_A_NAME]
    if dropped:
        notes.append(f"Searched without {', '.join(repr(w) for w in dict.fromkeys(dropped))}: query matches names only.")
    changes["query"] = " ".join(word for word in words if word not in _NOT_A_NAME) or None
    return filters.model_copy(update=changes), jain, notes


def search(session, user_id: int, filters: SearchFilters) -> SearchResults:
    user = session.get(User, user_id)
    if not user.city:
        raise ServiceError("CITY_REQUIRED", "Set a city on the profile before searching.")
    if filters.min_spice is not None and filters.max_spice is not None and filters.min_spice > filters.max_spice:
        raise ServiceError("INVALID_ARGUMENT", "min_spice is above max_spice.")
    allergens = allergens_for(session, user, filters.avoid_allergens)
    point = user_point(session, user)
    filters, jain, read = _read_query(filters)

    query = (
        select(Dish, Restaurant)
        .join(Restaurant, Dish.restaurant_id == Restaurant.id)
        .where(Restaurant.city == user.city, Restaurant.is_open)
    )
    if filters.veg_only:
        query = query.where(Dish.veg_type == "veg")
    if jain:
        query = query.where(Dish.veg_type == "veg", Dish.jain_friendly)
    if filters.max_price is not None:
        query = query.where(Dish.price <= filters.max_price)
    if filters.min_rating is not None:
        query = query.where(Restaurant.rating >= filters.min_rating)
    if filters.min_spice is not None:
        query = query.where(Dish.spice_level >= filters.min_spice)
    if filters.max_spice is not None:
        query = query.where(Dish.spice_level <= filters.max_spice)

    cuisine = (filters.cuisine or "").strip().lower()
    words = _words(filters.query)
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
    notes = unverified_note(allergens) + read
    closed = _closed_note(session, user.city, words)
    if closed:
        notes.append(closed)
    if not hits and (unsafe or not closed):
        notes.append(_nothing_found(session, user, filters, allergens, unsafe, jain))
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
