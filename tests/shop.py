"""Helpers for the cart, confirmation and order tests: a few dishes, users, and a way to race."""

import threading
from concurrent.futures import ThreadPoolExecutor

from twiggy.errors import ServiceError
from twiggy.geo import city_centre
from twiggy.models import User

from test_catalogue import CLOSED, DISHES, RESTAURANTS


def _dishes(restaurant_id):
    return [d for d in DISHES.values() if d["restaurant_id"] == restaurant_id]


def _open(city):
    return sorted(i for i, r in RESTAURANTS.items() if r["city"] == city and r["is_open"])


# An open Bengaluru restaurant with dishes both with and without dairy.
HOME = next(i for i in _open("Bengaluru") if {("dairy" in d["allergens"]) for d in _dishes(i)} == {True, False})
PLAIN = next(d["id"] for d in _dishes(HOME) if "dairy" not in d["allergens"])
DAIRY = next(d["id"] for d in _dishes(HOME) if "dairy" in d["allergens"])
ELSEWHERE = _dishes(next(i for i in _open("Bengaluru") if i != HOME))[0]["id"]
FAR = _dishes(_open("Pune")[0])[0]["id"]
SHUT = _dishes(CLOSED[0])[0]["id"]


def make_user(sessions, **fields) -> int:
    fields = {"city": "Bengaluru", "address": "1 Test Road", **fields}
    with sessions.begin() as session:
        user = User(**fields)
        user.lat, user.lng = city_centre(session, "Bengaluru")
        session.add(user)
        session.flush()
        return user.id


def run(sessions, function, *args, **kwargs):
    """One request: its own transaction, committed on return and rolled back on an error."""
    with sessions.begin() as session:
        return function(session, *args, **kwargs)


def at_once(*requests):
    """Start the requests together. Return each one's result, or the ServiceError it raised."""
    barrier = threading.Barrier(len(requests), timeout=10)

    def go(request):
        barrier.wait()
        try:
            return request()
        except ServiceError as error:
            return error

    with ThreadPoolExecutor(len(requests)) as pool:
        return [future.result(timeout=30) for future in [pool.submit(go, r) for r in requests]]
