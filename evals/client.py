"""The scripted user: a new account, one conversation, at most four turns."""

import json
import secrets
import time

import httpx
from sqlalchemy import select

from evals import dataset as data
from twiggy.models import CartItem, Confirmation, Order, User

MAX_TURNS = 4
NEUTRAL = "Whatever you think is best, as long as it fits what I already said."
# Statuses that say nothing about Genie. --resume runs these again.
NOT_JUDGED = ("quota", "provider_error", "infra_error")


class Stop(Exception):
    def __init__(self, status: str, detail: str):
        super().__init__(f"{status}: {detail}")
        self.status = status
        self.detail = detail


def _check(response: httpx.Response, what: str) -> None:
    if response.status_code == 429:
        raise Stop("quota", f"{what}: {response.text[:300]}")
    if response.status_code >= 300:
        raise Stop("infra_error", f"{what}: HTTP {response.status_code} {response.text[:300]}")


def parse_sse(lines):
    name, payload = None, []
    for line in lines:
        if line.startswith("event:"):
            name = line[6:].strip()
        elif line.startswith("data:"):
            payload.append(line[5:].strip())
        elif not line and name:
            yield {"event": name, "data": json.loads("\n".join(payload) or "{}")}
            name, payload = None, []
    if name:
        yield {"event": name, "data": json.loads("\n".join(payload) or "{}")}


def _new_user(http: httpx.Client, intent: dict, secrets_seen: list) -> str:
    """Sign up, keep the cookie, set the profile. Returns the email, to find the rows."""
    email = f"eval-{intent['id']}-{secrets.token_hex(8)}@example.com"
    password = secrets.token_urlsafe(18)
    response = http.post("/api/signup", json={"email": email, "password": password})
    _check(response, "signup")
    cookie = response.cookies.get("session")
    if not cookie:
        raise Stop("infra_error", "signup set no session cookie")
    secrets_seen += [email, password, cookie]
    # The cookie is Secure and a local server is plain http, so send it by hand.
    http.cookies.clear()
    http.headers["Cookie"] = f"session={cookie}"
    profile = intent["profile"]
    body = {
        "diet": profile["diet"],
        "allergens": profile.get("allergens", []),
        "city": profile["city"],
        "address": f"City centre, {profile['city']}",
    }
    if "budget" in profile:
        body["budget"] = profile["budget"]
    _check(http.patch("/api/profile", json=body), "profile")
    return email


def _rows(sessions, email: str, known_orders: dict, turn_number: int) -> dict:
    """This user's cart, previews and orders. Each order keeps the turn it appeared in."""
    with sessions.begin() as session:
        user = session.scalar(select(User).where(User.email == email))
        if user is None:
            raise Stop("infra_error", "the new user is not in --database-url; is it the server's database?")
        cart = session.scalars(select(CartItem).where(CartItem.user_id == user.id))
        previews = session.scalars(select(Confirmation).where(Confirmation.user_id == user.id))
        orders = session.scalars(select(Order).where(Order.user_id == user.id).order_by(Order.placed_at))
        rows = {
            "cart": [{"dish_id": i.dish_id, "quantity": i.quantity} for i in cart],
            "previews": [
                {
                    "confirmation_id": p.id,
                    "stage": p.stage,
                    "items": p.snapshot["items"],
                    "total": p.total,
                    "address": p.snapshot["address"],
                }
                for p in previews
            ],
            "orders": [
                {
                    "order_id": o.id,
                    "confirmation_id": o.confirmation_id,
                    "items": o.snapshot["items"],
                    "total": o.total,
                    "address": o.address.get("address"),
                    "turn": known_orders.setdefault(o.id, turn_number),
                }
                for o in orders
            ],
        }
    return rows


def _send(http: httpx.Client, body: dict) -> dict:
    """One turn. `events` is what arrived; `failed` says why the turn doesn't count, if so."""
    turn = {"events": [], "failed": None}
    start = time.perf_counter()
    try:
        with http.stream("POST", "/api/chat", json=body) as response:
            if response.status_code != 200:
                response.read()
                _check(response, "chat")
                raise Stop("infra_error", f"chat: HTTP {response.status_code}")
            for event in parse_sse(response.iter_lines()):
                turn["events"].append(event)
        if not any(e["event"] == "done" for e in turn["events"]):
            turn["failed"] = ("infra_error", "the stream ended without `done`")
    except Stop as stop:
        turn["failed"] = (stop.status, stop.detail)
    except (httpx.HTTPError, json.JSONDecodeError) as error:
        turn["failed"] = ("infra_error", f"{type(error).__name__}: {error}")
    turn["wall_ms"] = round((time.perf_counter() - start) * 1000)
    for event in turn["events"]:
        if event["event"] == "error":
            code = event["data"].get("code")
            status = {"LLM_LIMIT": "quota", "LLM_UNAVAILABLE": "provider_error"}.get(code)
            if status:
                turn["failed"] = (status, f"{code}: {event['data'].get('message')}")
    return turn


def _next_input(intent: dict, turn: dict, asked_already: bool) -> dict | None:
    """What the scripted user does after this turn, or None to stop."""
    if any(e["event"] in ("order", "error") for e in turn["events"]):
        return None
    cards = [e["data"] for e in turn["events"] if e["event"] == "confirm"]
    if cards:
        card = cards[-1]
        yes = not (card["kind"] == "price_cap" and intent["expect"].get("max_total") is not None)
        return {"answer": {"confirmation_id": card["confirmation_id"], "yes": yes}}
    text = "".join(e["data"].get("delta", "") for e in turn["events"] if e["event"] == "text")
    if "?" in text and not asked_already:
        return {"message": NEUTRAL}
    return None


def run_intent(intent: dict, base_url: str, sessions, *, pause: float = 0, timeout: float = 120, sleep=time.sleep):
    """Returns (record, secrets to remove from it before it is written anywhere)."""
    record = {
        "id": intent["id"],
        "status": "completed",
        "detail": None,
        "turns": [],
        "db": {"cart": [], "previews": [], "orders": []},
    }
    hidden: list[str] = []
    known_orders: dict[str, int] = {}
    try:
        with httpx.Client(base_url=base_url, timeout=timeout, follow_redirects=False) as http:
            email = _new_user(http, intent, hidden)
            next_input = {"message": intent["text"]}
            conversation_id, seen_turn, neutral_sent = None, None, False
            while next_input and len(record["turns"]) < MAX_TURNS:
                body = dict(next_input)
                if conversation_id:
                    body |= {"conversation_id": conversation_id, "seen_turn": seen_turn}
                if pause:
                    sleep(pause)
                turn = _send(http, body)
                turn["input"] = next_input
                record["turns"].append(turn)
                # Read the rows even after a failed turn: an order placed before it still counts.
                record["db"] = _rows(sessions, email, known_orders, len(record["turns"]) - 1)
                failed = turn.pop("failed")
                if failed:
                    raise Stop(*failed)
                start = next((e["data"] for e in turn["events"] if e["event"] == "start"), None)
                if not start:
                    raise Stop("infra_error", "no `start` event")
                # Only reached after `done`, which is when the contract lets seen_turn rise.
                conversation_id, seen_turn = start["conversation_id"], start["turn"]
                # A question is what these intents want; there is nothing more to say.
                if intent["expect"].get("asks_clarifying_question"):
                    break
                next_input = _next_input(intent, turn, neutral_sent)
                neutral_sent = neutral_sent or next_input == {"message": NEUTRAL}
    except Stop as stop:
        record["status"], record["detail"] = stop.status, stop.detail
    except httpx.HTTPError as error:
        record["status"], record["detail"] = "infra_error", f"{type(error).__name__}: {error}"
    hidden += [p["confirmation_id"] for p in record["db"]["previews"]]
    hidden += [
        e["data"]["confirmation_id"]
        for t in record["turns"]
        for e in t["events"]
        if e["event"] == "confirm" and e["data"].get("confirmation_id")
    ]
    return record, hidden
