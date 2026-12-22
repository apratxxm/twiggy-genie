"""Genie's side of /mcp: the client session, errors, the limits said in chat, and what they refuse."""

import logging
import re
from contextlib import asynccontextmanager
from dataclasses import dataclass

import anyio
import httpx2
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from twiggy.genie.events import ToolsUnavailable
from twiggy.models import Dish
from twiggy.services import carts

log = logging.getLogger("twiggy.genie")

WITH_ALLERGENS = ("search_restaurants", "add_to_cart", "preview_order")
NEVER_OFFERED = "place_order"  # only code places an order, after the user's yes
SEARCH_LIMIT = 5  # restaurants, when the model doesn't say; keeps the model's input small


@dataclass
class Result:
    ok: bool
    data: dict | None = None
    code: str | None = None  # None on success, or when the failure has no code of ours
    message: str = ""


def parse_error(text: str) -> tuple[str | None, str]:
    """`Error executing tool x: CODE: message` -> (CODE, message). The only place that reads it."""
    text = re.sub(r"^Error executing tool [^:]+: ", "", text)
    match = re.match(r"([A-Z][A-Z0-9_]+): (.*)", text, re.DOTALL)
    return (match[1], match[2]) if match else (None, text)


class ToolSession:
    def __init__(self, session: ClientSession, timeout: float):
        self.session = session
        self.timeout = timeout

    async def definitions(self, allow_cancel: bool) -> list[dict]:
        """The tools the model is offered this turn, in OpenAI's shape."""
        with anyio.fail_after(self.timeout):
            tools = (await self.session.list_tools()).tools
        return [
            {
                "type": "function",
                "function": {"name": t.name, "description": t.description, "parameters": _simplify(t.input_schema)},
            }
            for t in tools
            if t.name != NEVER_OFFERED and (t.name != "cancel_order" or allow_cancel)
        ]

    async def call(self, name: str, arguments: dict) -> Result:
        """Run one tool. Once started it is waited for, even if the user has gone."""
        try:
            with anyio.fail_after(self.timeout, shield=True):
                result = await self.session.call_tool(name, arguments)
        except Exception as error:  # the outcome is unknown, so it is never retried
            log.warning("tool call failed: %s", type(error).__name__)
            raise ToolsUnavailable from None
        if not result.is_error:
            return Result(True, result.structured_content)
        code, message = parse_error(" ".join(getattr(block, "text", "") for block in result.content))
        return Result(False, code=code, message=message)


def _simplify(schema):
    """Drop titles and "or null", which only cost tokens and confuse some models."""
    if isinstance(schema, list):
        return [_simplify(item) for item in schema]
    if not isinstance(schema, dict):
        return schema
    options = [o for o in schema.get("anyOf", []) if o != {"type": "null"}]
    if len(options) == 1:
        schema = {**{k: v for k, v in schema.items() if k != "anyOf"}, **options[0]}
    # "title" as a key of `properties` would be an argument's name, so only drop the text ones.
    return {k: _simplify(v) for k, v in schema.items() if not (k == "title" and isinstance(v, str))}


@asynccontextmanager
async def open_session(app, token: str, timeout: float):
    """An MCP client of this same app, over an in-process transport: no network, same auth."""
    public = app.state.settings.public_url
    async with httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=app),
        headers={"Authorization": f"Bearer {token}"},
        timeout=timeout + 5,
    ) as http:
        async with streamable_http_client(f"{public}/mcp", http_client=http) as streams:
            async with ClientSession(streams[0], streams[1]) as session:
                with anyio.fail_after(timeout):
                    await session.initialize()
                yield ToolSession(session, timeout)


def attach_limits(name: str, arguments: dict, allergens: list[str], veg_only: bool) -> dict:
    """Add what the user said in chat, whatever the model sent."""
    arguments = dict(arguments)
    if name in WITH_ALLERGENS and allergens:
        sent = arguments.get("avoid_allergens")
        sent = sent.split(",") if isinstance(sent, str) else sent if isinstance(sent, list) else []
        sent = [s.strip() for s in sent if isinstance(s, str) and s.strip()]
        arguments["avoid_allergens"] = list(dict.fromkeys([*allergens, *sent]))
    if name == "search_restaurants":
        arguments.setdefault("limit", SEARCH_LIMIT)
        if veg_only:
            arguments["veg_only"] = True
    return arguments


def veg_refusal(sessions, user_id: int, name: str, arguments: dict) -> str | None:
    """With veg only on: why this call may not run, or None. The server doesn't know what was said in chat."""
    if name not in ("add_to_cart", "update_cart_item", "preview_order"):
        return None
    dish_id = arguments.get("dish_id", arguments.get("item_id"))
    dish_id = dish_id.strip() if isinstance(dish_id, str) else ""
    with sessions.begin() as session:
        lines = carts.cart_lines(session, user_id)
        if name == "preview_order":
            others = [dish.name for _, dish in lines if dish.veg_type != "veg"]
            if others:
                return f"You asked for veg only, and the cart has: {', '.join(others)}. Remove them first."
            return None
        if name == "update_cart_item":
            current = next((item.quantity for item, dish in lines if dish.id == dish_id), 0)
            wanted = arguments.get("quantity", arguments.get("qty"))
            if str(wanted).isdigit() and int(wanted) <= current:
                return None  # taking some away is always fine
        dish = session.get(Dish, dish_id)
        if dish is None or dish.veg_type != "veg":
            return f"You asked for veg only, and {dish.name if dish else 'that dish'} isn't known to be veg."
    return None
