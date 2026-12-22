"""Check a running Twiggy the way an MCP client would use it.

    python scripts/smoke.py https://your-app.vercel.app

It makes a new test user and, if everything works, places one order for that user.
Exit code 0 means every check passed.
"""

import re
import sys

import anyio
import httpx2
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

TOOLS = {
    "search_restaurants", "get_menu", "add_to_cart", "update_cart_item", "view_cart",
    "preview_order", "place_order", "track_order", "cancel_order",
}  # fmt: skip
PROFILE = {"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru"}
TIMEOUT = 60  # a sleeping database takes a few seconds to wake

failures = []


class Failed(Exception):
    pass


def expect(condition, message: str) -> None:
    if not condition:
        raise Failed(message)


def reason(error: BaseException) -> str:
    """The MCP client wraps errors in groups; show the one inside."""
    while isinstance(error, BaseExceptionGroup):
        error = error.exceptions[0]
    return str(error) or type(error).__name__


def report(name: str, error: str | None = None) -> None:
    print(f"FAIL {name}: {error}" if error else f"PASS {name}", flush=True)
    if error:
        failures.append(name)


async def check(name: str, step, *needs):
    """Run one step and print the result. A step whose input is missing fails without running."""
    if any(value is None for value in needs):
        report(name, "not run, an earlier step failed")
        return None
    try:
        value = await step(*needs)
    except Exception as error:
        report(name, reason(error))
        return None
    report(name)
    return value


async def call(session: ClientSession, tool: str, arguments: dict) -> dict:
    result = await session.call_tool(tool, arguments)
    text = " ".join(getattr(block, "text", "") for block in result.content)
    expect(not result.is_error, text)
    return result.structured_content


async def run(base: str) -> None:
    async with httpx2.AsyncClient(base_url=base, timeout=TIMEOUT) as web:

        async def health():
            response = await web.get("/api/health")
            expect(response.status_code == 200, f"HTTP {response.status_code}: {response.text[:200]}")
            return True

        async def eval_token():
            response = await web.post("/api/eval/token", json=PROFILE)
            expect(response.status_code == 200, f"HTTP {response.status_code}: {response.text[:200]}")
            return response.json()["token"]

        async def web_app():
            page = await web.get("/", headers={"Accept": "text/html"})
            html = page.headers.get("content-type", "").startswith("text/html")
            expect(page.status_code == 200 and html, f"/ gave HTTP {page.status_code}; was web/ built?")
            expect("content-security-policy" in page.headers, "/ has no Content-Security-Policy")
            asset = re.search(r'src="(/assets/[^"]+\.js)"', page.text)
            expect(asset, "/ loads no script from /assets")
            script = await web.get(asset[1])
            expect(script.status_code == 200, f"{asset[1]} gave HTTP {script.status_code}")
            return True

        async def bad_token():
            response = await web.post(
                "/mcp",
                json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
                headers={"Authorization": "Bearer not-a-token", "Accept": "application/json, text/event-stream"},
            )
            expect(response.status_code == 401, f"HTTP {response.status_code}, wanted 401")
            return True

        await check("health", health)
        token = await check("eval token", eval_token)
        await check("bad token gets 401", bad_token)
        await check("web app", web_app)

    steps = ("tool list", "search", "menu", "add to cart", "preview", "place order")
    if token is None:
        for name in steps:
            report(name, "not run, there is no token")
        return

    done = 0  # how many of the steps have been reported
    try:
        async with httpx2.AsyncClient(headers={"Authorization": f"Bearer {token}"}, timeout=TIMEOUT) as http:
            async with streamable_http_client(f"{base}/mcp", http_client=http) as streams:
                async with ClientSession(streams[0], streams[1]) as session:
                    await session.initialize()

                    async def tool_list():
                        names = {tool.name for tool in (await session.list_tools()).tools}
                        expect(names == TOOLS, f"missing {sorted(TOOLS - names)}, extra {sorted(names - TOOLS)}")
                        return True

                    async def search():
                        found = (await call(session, "search_restaurants", {"limit": 5}))["restaurants"]
                        found = [r for r in found if r["dishes"]]
                        expect(found, "no restaurant with a dish; was the database seeded?")
                        return found[0]

                    async def menu(restaurant):
                        arguments = {"restaurant_id": restaurant["restaurant_id"]}
                        dishes = (await call(session, "get_menu", arguments))["dishes"]
                        allowed = [d for d in dishes if d["allowed"]]
                        expect(allowed, "no dish this user can eat")
                        return allowed[0]

                    async def add(dish):
                        cart = await call(session, "add_to_cart", {"dish_id": dish["dish_id"], "replace_cart": True})
                        expect([i["dish_id"] for i in cart["items"]] == [dish["dish_id"]], f"cart is {cart['items']}")
                        return True

                    async def preview(_added):
                        return (await call(session, "preview_order", {}))["confirmation_id"]

                    async def place(confirmation_id):
                        result = await call(session, "place_order", {"confirmation_id": confirmation_id})
                        if result["status"] == "needs_second_confirmation":
                            arguments = {"confirmation_id": result["confirmation_id"]}
                            result = await call(session, "place_order", arguments)
                        expect(result["status"] == "placed" and result["order_id"], f"got {result}")
                        return result["order_id"]

                    await check(steps[0], tool_list)
                    done = 1
                    restaurant = await check(steps[1], search)
                    done = 2
                    dish = await check(steps[2], menu, restaurant)
                    done = 3
                    added = await check(steps[3], add, dish)
                    done = 4
                    confirmation_id = await check(steps[4], preview, added)
                    done = 5
                    await check(steps[5], place, confirmation_id)
                    done = 6
    except Exception as error:
        for name in steps[done:]:
            report(name, reason(error))
        if done == len(steps):
            report("MCP session", reason(error))


def main() -> int:
    if len(sys.argv) != 2 or not sys.argv[1].startswith(("http://", "https://")):
        print(__doc__)
        return 2
    anyio.run(run, sys.argv[1].rstrip("/"))
    print(f"{len(failures)} failed" if failures else "all passed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
