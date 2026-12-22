"""Cities, distance and delivery time."""

import math

from sqlalchemy import func, select

from twiggy.models import Restaurant

SPEED_KMH = 20

CITY_ALIASES = {
    "bangalore": "Bengaluru",
    "bengaluru": "Bengaluru",
    "bombay": "Mumbai",
    "mumbai": "Mumbai",
    "madras": "Chennai",
    "chennai": "Chennai",
    "delhi": "Delhi",
    "new delhi": "Delhi",
    "hyderabad": "Hyderabad",
    "pune": "Pune",
    "poona": "Pune",
}


def normalise_city(name: str) -> str | None:
    """The dataset's spelling of a city, or None if we don't deliver there."""
    city = name.split(",")[0]  # "Bengaluru, India"
    return CITY_ALIASES.get(" ".join(city.split()).lower())


def city_centre(session, city: str) -> tuple[float, float] | None:
    """Mean position of the city's restaurants."""
    query = select(func.avg(Restaurant.lat), func.avg(Restaurant.lng)).where(Restaurant.city == city)
    lat, lng = session.execute(query).one()
    return None if lat is None else (lat, lng)


def distance_km(a: tuple[float, float], b: tuple[float, float]) -> float:
    """Haversine distance between two (lat, lng) points."""
    lat1, lng1, lat2, lng2 = map(math.radians, (*a, *b))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lng2 - lng1) / 2) ** 2
    return 2 * 6371 * math.asin(math.sqrt(h))


def eta_minutes(prep_minutes: int, km: float) -> int:
    return math.ceil(prep_minutes + km / SPEED_KMH * 60)
