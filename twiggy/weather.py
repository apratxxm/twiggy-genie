"""The weather in a city, for one of the chat's suggestions. From Open-Meteo, which needs no key.

Only the city centres below are ever sent: nothing about the user goes with the request.
"""

import json
import time

import httpx2

URL = "https://api.open-meteo.com/v1/forecast"
CENTRES = {
    "Bengaluru": (12.97, 77.59),
    "Chennai": (13.08, 80.27),
    "Delhi": (28.61, 77.21),
    "Hyderabad": (17.39, 78.49),
    "Mumbai": (19.08, 72.88),
    "Pune": (18.52, 73.86),
}
# Open-Meteo's weather codes for drizzle, rain, showers and thunderstorms.
RAIN_CODES = {51, 53, 55, 56, 57, 61, 63, 65, 66, 67, 80, 81, 82, 95, 96, 97, 99}
HOT_FROM = 32  # degrees Celsius
COLD_UP_TO = 18
TIMEOUT = 2.0  # for each step, and for the body as a whole (not the headers)
MAX_BYTES = 10_000
KEEP_SECONDS = 30 * 60
RETRY_SECONDS = 60  # after a failure, so that one bad moment doesn't last half an hour

_cache: dict[str, tuple[float, str | None]] = {}  # city -> (good until, state)


def state_of(temperature: float, code: int) -> str | None:
    if code in RAIN_CODES:
        return "rain"
    if temperature >= HOT_FROM:
        return "hot"
    if temperature <= COLD_UP_TO:
        return "cold"
    return None


def _ask(city: str, transport: httpx2.BaseTransport | None) -> dict:
    latitude, longitude = CENTRES[city]
    params = {"latitude": latitude, "longitude": longitude, "current": "temperature_2m,weather_code"}
    give_up = time.monotonic() + TIMEOUT
    body = b""
    with httpx2.Client(transport=transport, timeout=TIMEOUT) as http:
        with http.stream("GET", URL, params=params, headers={"User-Agent": "twiggy-genie"}) as response:
            response.raise_for_status()
            # The client's timeout starts again with every piece, so a slow trickle needs its own limit.
            for piece in response.iter_bytes():
                body += piece
                if len(body) > MAX_BYTES or time.monotonic() > give_up:
                    raise ValueError("The weather answer is too long or too slow.")
    return json.loads(body)["current"]


def weather_in(city: str | None, transport: httpx2.BaseTransport | None = None) -> str | None:
    """"rain", "hot", "cold", or None: mild, an unknown city, or no answer."""
    if city not in CENTRES:
        return None
    until, state = _cache.get(city, (0.0, None))
    if time.monotonic() < until:
        return state

    try:
        current = _ask(city, transport)
        state = state_of(float(current["temperature_2m"]), int(current["weather_code"]))
        keep = KEEP_SECONDS
    except Exception:  # a suggestion is never worth an error
        state, keep = None, RETRY_SECONDS
    _cache[city] = (time.monotonic() + keep, state)
    return state
