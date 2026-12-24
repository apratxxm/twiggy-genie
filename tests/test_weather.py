"""The weather suggestion: what it reads, what it sends, and that it never fails loudly."""

import httpx2
import pytest

from twiggy import weather

PASSWORD = "a long password"
ADDRESS = "14, 2nd Cross, Indiranagar 560038"


class FakeService:
    """Stands in for Open-Meteo and keeps what it was asked."""

    def __init__(self):
        self.requests = []
        self.answer = lambda: httpx2.Response(200, json={"current": {"temperature_2m": 25.0, "weather_code": 0}})
        self.transport = httpx2.MockTransport(self.handle)

    def handle(self, request):
        self.requests.append(request)
        return self.answer()

    def says(self, temperature, code):
        body = {"current": {"temperature_2m": temperature, "weather_code": code}}
        self.answer = lambda: httpx2.Response(200, json=body)


@pytest.fixture
def service(app):
    weather._cache.clear()
    service = FakeService()
    app.state.weather_transport = service.transport
    yield service
    weather._cache.clear()


@pytest.fixture
def clock(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(weather.time, "monotonic", lambda: now[0])
    return now


@pytest.mark.parametrize("temperature, code, state", [
    (25, 61, "rain"), (35, 95, "rain"), (10, 51, "rain"), (24, 80, "rain"),
    (32, 0, "hot"), (41.5, 3, "hot"),
    (18, 0, "cold"), (6, 45, "cold"),
    (25, 0, None), (31.9, 3, None), (18.1, 2, None),
])  # fmt: skip
def test_each_state(service, temperature, code, state):
    service.says(temperature, code)
    assert weather.weather_in("Pune", service.transport) == state


def test_every_city_we_deliver_to_has_a_centre():
    from twiggy.geo import CITY_ALIASES

    assert set(weather.CENTRES) == set(CITY_ALIASES.values())


def timeout():
    raise httpx2.ConnectTimeout("too slow")


@pytest.mark.parametrize("answer", [
    timeout,
    lambda: httpx2.Response(500),
    lambda: httpx2.Response(429, json={"error": True}),
    lambda: httpx2.Response(200, text="<html>"),
    lambda: httpx2.Response(200, json={}),
    lambda: httpx2.Response(200, json=[]),
    lambda: httpx2.Response(200, json={"current": {"temperature_2m": None, "weather_code": 0}}),
    lambda: httpx2.Response(200, json={"current": {"temperature_2m": "warm", "weather_code": 0}}),
    lambda: httpx2.Response(200, json={"current": {"temperature_2m": 25}}),
])  # fmt: skip
def test_a_failure_is_no_weather(service, answer):
    service.answer = answer
    assert weather.weather_in("Delhi", service.transport) is None


class Pieces(httpx2.SyncByteStream):
    """A good answer that comes one byte at a time, with `wait` called before each, or a very long one."""

    def __init__(self, wait, padding=0):
        self.body = b'{"current": {"temperature_2m": 40, "weather_code": 0}}' + b" " * padding
        self.wait, self.sent = wait, 0

    def __iter__(self):
        for byte in self.body:
            self.wait()
            self.sent += 1
            yield bytes([byte])


@pytest.mark.parametrize("seconds, padding, state", [(0, 0, "hot"), (0.5, 0, None), (0, 50_000, None)])
def test_a_slow_trickle_or_a_huge_answer_is_cut_off(service, clock, seconds, padding, state):
    def wait():
        clock[0] += seconds

    pieces = Pieces(wait, padding)
    service.answer = lambda: httpx2.Response(200, stream=pieces)
    assert weather.weather_in("Pune", service.transport) == state
    if state is None:
        assert pieces.sent <= (5 if seconds else weather.MAX_BYTES + 1)


def test_an_unknown_city_asks_nobody(service):
    for city in (None, "", "Jaipur", "pune"):
        assert weather.weather_in(city, service.transport) is None
    assert service.requests == []


def test_one_request_per_city_per_half_hour(service, clock):
    service.says(40, 0)
    assert weather.weather_in("Pune", service.transport) == "hot"
    service.says(10, 0)
    clock[0] += 29 * 60
    assert weather.weather_in("Pune", service.transport) == "hot"
    assert weather.weather_in("Delhi", service.transport) == "cold"
    assert len(service.requests) == 2
    clock[0] += 61
    assert weather.weather_in("Pune", service.transport) == "cold"
    assert len(service.requests) == 3


def test_a_failure_is_retried_after_a_minute(service, clock):
    service.answer = timeout
    assert weather.weather_in("Pune", service.transport) is None
    service.says(40, 0)
    assert weather.weather_in("Pune", service.transport) is None
    assert len(service.requests) == 1
    clock[0] += 61
    assert weather.weather_in("Pune", service.transport) == "hot"


def sign_up(client, **profile):
    assert client.post("/api/signup", json={"email": "asha@example.com", "password": PASSWORD}).status_code == 201
    assert client.patch("/api/profile", json=profile).status_code == 200


def test_the_route_answers_for_the_profile_city_and_sends_only_its_centre(client, service):
    sign_up(client, city="Mumbai", address=ADDRESS, lat=19.1234, lng=72.9876)
    service.says(27, 63)
    response = client.get("/api/weather", headers={"user-agent": "Ashas-Phone", "x-forwarded-for": "203.0.113.7"})
    assert response.status_code == 200 and response.json() == {"state": "rain"}

    [sent] = service.requests
    assert sent.method == "GET" and sent.url.host == "api.open-meteo.com" and sent.content == b""
    assert dict(sent.url.params) == {
        "latitude": "19.08",
        "longitude": "72.88",
        "current": "temperature_2m,weather_code",
    }
    assert sent.headers["user-agent"] == "twiggy-genie"
    assert set(sent.headers) <= {"host", "accept", "accept-encoding", "connection", "user-agent"}


def test_the_route_with_no_city_or_no_answer(client, service):
    assert client.post("/api/signup", json={"email": "asha@example.com", "password": PASSWORD}).status_code == 201
    assert client.get("/api/weather").json() == {"state": None}
    assert service.requests == []
    client.patch("/api/profile", json={"city": "Chennai"})
    service.answer = timeout
    response = client.get("/api/weather")
    assert response.status_code == 200 and response.json() == {"state": None}


def test_signed_out_is_refused(client, service):
    response = client.get("/api/weather")
    assert response.status_code == 401 and response.json()["code"] == "NOT_LOGGED_IN"
    assert service.requests == []
