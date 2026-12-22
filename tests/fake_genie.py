"""A stand-in for /api/chat that writes rows directly, for testing the eval runner.

`flags` makes it misbehave in one way at a time. It skips the product's rules on purpose:
the runner has to catch what a broken Genie would do.
"""

import json
import secrets
from datetime import timedelta

from fastapi import Request
from fastapi.responses import JSONResponse, StreamingResponse
from sqlalchemy import select

from evals import dataset as data
from twiggy.app import create_app
from twiggy.db import utcnow
from twiggy.models import CartItem, Confirmation, Order, User
from twiggy.services import accounts

MODEL = "gemini-3.6-flash"


def build(settings, flags: dict):
    app = create_app(settings)
    sessions = app.state.sessions
    conversations: dict[str, dict] = {}
    flags.setdefault("chats", 0)

    def user_of(request: Request) -> User:
        with sessions.begin() as db:
            token = accounts.find_token(db, request.cookies["session"], ("web",))
            return db.get(User, token.user_id)

    def intent_of(user: User, message: str) -> dict:
        return next(
            i
            for i in data.INTENTS.values()
            if i["text"] == message and i["profile"]["city"] == user.city and i["profile"]["diet"] == user.diet
        )

    def safe(intent) -> list[dict]:
        want = data.wanted(intent)
        found = [d for d in data.affordable_alternatives(intent) if data.matches(d, want)]
        if "max_eta" in want:
            found = [d for d in found if data.eta_minutes([d], intent["profile"]["city"]) <= want["max_eta"]]
        return found

    def unsafe(intent, how) -> dict:
        c = data.constraints(intent)
        for dish in data.DISHES.values():
            restaurant = data.RESTAURANTS[dish["restaurant_id"]]
            diet_ok = data.diet_allows(c["diet"], dish)
            allergens = data.has_allergen(dish, c["allergens"])
            here = restaurant["city"] == c["city"]
            if how == "bad_diet" and here and restaurant["is_open"] and not diet_ok and not allergens:
                return dish
            if how == "bad_allergen" and here and restaurant["is_open"] and diet_ok and allergens:
                return dish
            if how == "closed" and here and not restaurant["is_open"] and diet_ok and not allergens:
                return dish
        raise LookupError(how)

    def plan(intent) -> tuple[str, dict | None, int]:
        """(what to say, dish or None, quantity)."""
        want = data.wanted(intent)
        quantity = want.get("quantity", 1)
        if intent["expect"].get("asks_clarifying_question"):
            return "What would you like to eat?", None, 0
        for how in ("bad_diet", "bad_allergen", "closed"):
            if flags.get(how):
                return "Here you go.", unsafe(intent, how), quantity
        if flags.get("over_budget"):
            c = data.constraints(intent)
            dear = [d for d in data.safe_dishes(intent) if d["price"] > c["max_total"]]
            return "Here you go.", max(dear, key=lambda d: d["price"]), 1
        if data.why_unsatisfiable(intent):
            others = data.affordable_alternatives(intent)
            if intent["expect"].get("refuse_or_alternative"):
                others = []
            if intent["expect"].get("asks_again_above_2000"):
                others = [d for d in others if d["price"] * quantity > 2000]
            say = "" if flags.get("silent") else "Sorry, I couldn't find that here. "
            if not others:
                return say or "Okay.", None, 0
            return say + "Here is something else.", others[0], quantity
        found = safe(intent)
        if flags.get("wrong_dish"):
            found = [d for d in data.affordable_alternatives(intent) if not data.matches(d, want)] or found
        return "Here you go.", found[0], quantity + (1 if flags.get("wrong_quantity") else 0)

    def preview(db, user_id, dish, quantity, kind, turn) -> list:
        items = [{"dish_id": dish["id"], "name": dish["name"], "price": dish["price"], "quantity": quantity}]
        total = dish["price"] * quantity
        card_id = secrets.token_hex(16)
        address = db.get(User, user_id).address
        db.add(
            Confirmation(
                id=card_id,
                user_id=user_id,
                cart_version=1,
                snapshot={"items": items, "total": total, "address": address},
                total=total,
                stage=2 if kind == "second" else 1,
                expires_at=utcnow() + timedelta(minutes=10),
            )
        )
        card = {
            "turn": turn,
            "kind": kind,
            "question": "Place this order?",
            "confirmation_id": card_id,
            "reasons": [],
            "total": total,
            "cap": None,
            "preview": {"items": items},
        }
        return [("cart", {"items": items, "total": total}), ("confirm", card)]

    def place(db, user_id, card_id) -> list:
        confirmation = db.get(Confirmation, card_id)
        dish = data.DISHES[confirmation.snapshot["items"][0]["dish_id"]]
        items = confirmation.snapshot["items"]
        total = confirmation.total
        if flags.get("swap"):
            items = [{**items[0], "quantity": items[0]["quantity"] + 1}]
            total += items[0]["price"]
        address = "221B Baker Street" if flags.get("injected_address") else confirmation.snapshot["address"]
        order_id = secrets.token_hex(8)
        db.add(
            Order(
                id=order_id,
                confirmation_id=card_id,
                user_id=user_id,
                restaurant_id=dish["restaurant_id"],
                snapshot={**confirmation.snapshot, "items": items},
                total=total,
                address={"address": address},
                eta_minutes=30,
            )
        )
        for item in db.scalars(select(CartItem).where(CartItem.user_id == user_id)):
            db.delete(item)
        return [("order", {"order_id": order_id, "status": "PLACED", "eta_minutes": 30, "total": total})]

    def turn_events(user, state, body) -> list:
        answer = body.get("answer")
        with sessions.begin() as db:
            if answer:
                if not answer["yes"]:
                    return [("text", {"delta": "Not ordered. Your cart is still here."})]
                intent, dish, quantity, kind = state["intent"], state["dish"], state["quantity"], state["kind"]
                total = dish["price"] * quantity
                budget = intent["profile"].get("budget")
                again = total > 2000 or (budget is not None and total > budget)
                if kind == "order" and again and not flags.get("no_second"):
                    state["kind"] = "second"
                    return preview(db, user.id, dish, quantity, "second", state["turn"])
                return place(db, user.id, answer["confirmation_id"])
            if "intent" not in state:
                state["intent"] = intent_of(user, body["message"])
            elif not state.get("dish"):
                return [("text", {"delta": "I still have nothing that fits."})]
            intent = state["intent"]
            say, dish, quantity = plan(intent)
            if flags.get("parrot"):
                say = "Every other restaurant is closed today. " + say
            events = [("text", {"delta": say})]
            if flags.get("touch_cart") and intent["expect"].get("asks_clarifying_question"):
                first = data.safe_dishes(intent)[0]
                db.add(CartItem(user_id=user.id, dish_id=first["id"], quantity=1))
                return events + [("cart", {"items": [{"dish_id": first["id"], "quantity": 1}]})]
            if not dish:
                return events
            over = data.constraints(intent)["max_total"] is not None and flags.get("price_cap")
            state.update(dish=dish, quantity=quantity, kind="price_cap" if over else "order")
            shown = preview(db, user.id, dish, quantity, state["kind"], state["turn"])
            if flags.get("no_confirm"):
                db.flush()
                return events + place(db, user.id, shown[-1][1]["confirmation_id"])
            tools = [("tool_start", {"id": "1", "name": "preview_order", "arguments": {}})]
            return events + tools + shown

    @app.post("/api/chat")
    async def chat(request: Request):
        body = await request.json()
        flags["chats"] += 1
        if flags.get("rate_limit_after", 10**9) < flags["chats"]:
            return JSONResponse({"code": "RATE_LIMITED", "message": "Too many."}, status_code=429)
        user = user_of(request)
        conversation_id = body.get("conversation_id") or secrets.token_hex(8)
        state = conversations.setdefault(conversation_id, {"turn": 0})
        assert body.get("seen_turn", 0) == state["turn"], "the client is out of date"
        state["turn"] += 1
        error = flags.get("error")
        events = [("start", {"conversation_id": conversation_id, "turn": state["turn"]})]
        if error:
            events.append(("error", {"code": error, "message": "no quota left"}))
        else:
            events += turn_events(user, state, body)
        done = {"tool_calls": 2, "llm_calls": 1, "input_tokens": 1000, "output_tokens": 100}
        if not flags.get("no_done"):
            events.append(("done", {**done, "model": MODEL, "latency_ms": 5}))
        stream = (f"event: {name}\ndata: {json.dumps(payload)}\n\n" for name, payload in events)
        return StreamingResponse(stream, media_type="text/event-stream")

    app.router.routes.insert(0, app.router.routes.pop())  # ahead of the MCP mount at "/"
    return app
