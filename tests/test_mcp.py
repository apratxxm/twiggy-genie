"""/mcp over HTTP with the real MCP client. Rules are the fake from conftest."""

import json

import anyio
import httpx
import httpx2
import pytest
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from mcp.server.mcpserver.exceptions import ToolError
from sqlalchemy import select, update

from twiggy.db import utcnow
from twiggy.models import Cart, Token, User
from twiggy.strict_args import check_arguments

from test_catalogue import CLOSED, DISHES, INJECTED, PLANTED, RESTAURANTS

# A restaurant that has dishes with dairy, so that a dairy filter has something to do.
WITH_DAIRY = min(d["restaurant_id"] for d in DISHES.values() if "dairy" in d["allergens"])

INITIALIZE = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}},
}


def post(server, token=None, **headers):
    headers = {"Accept": "application/json, text/event-stream", **headers}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return httpx.post(f"{server}/mcp", json=INITIALIZE, headers=headers, timeout=5)


def text_of(result):
    return " ".join(block.text for block in result.content)


def test_token_is_required(server, eval_token):
    assert post(server).status_code == 401
    assert post(server, "made-up").status_code == 401
    assert post(server, eval_token()).status_code == 200


@pytest.mark.parametrize("change", [{"expires_at": utcnow()}, {"revoked_at": utcnow()}, {"kind": "web"}])
def test_dead_or_wrong_kind_of_token(server, eval_token, app, change):
    token = eval_token()
    with app.state.sessions.begin() as db:
        db.execute(update(Token).values(**change))
    assert post(server, token).status_code == 401


def test_host_allowlist(server, eval_token):
    token = eval_token()
    assert post(server, token, Host="twiggy.example").status_code == 200
    assert post(server, token, Host="evil.example").status_code == 421


def test_mcp_token_from_the_profile_page_works_until_revoked(server):
    with httpx.Client(base_url=server, timeout=5) as web:
        response = web.post("/api/signup", json={"email": "a@example.com", "password": "long enough"})
        # The cookie is Secure and this test server is plain http, so send it by hand.
        web.headers["Cookie"] = f"session={response.cookies['session']}"
        first = web.post("/api/mcp-token").json()["token"]
        assert post(server, first).status_code == 200
        second = web.post("/api/mcp-token").json()["token"]
        assert post(server, first).status_code == 401
        assert post(server, second).status_code == 200
        web.delete("/api/mcp-token")
        assert post(server, second).status_code == 401


def test_tool_list_has_typed_outputs_and_no_user_id(server, eval_token):
    token = eval_token()

    async def run():
        with anyio.fail_after(10):
            headers = {"Authorization": f"Bearer {token}"}
            async with httpx2.AsyncClient(headers=headers, timeout=5) as http:
                async with streamable_http_client(f"{server}/mcp", http_client=http) as streams:
                    async with ClientSession(streams[0], streams[1]) as session:
                        await session.initialize()
                        return (await session.list_tools()).tools

    tools = {t.name: t for t in anyio.run(run)}
    assert set(tools) == {
        "search_restaurants", "get_menu", "add_to_cart", "update_cart_item", "view_cart",
        "preview_order", "place_order", "track_order", "cancel_order",
    }  # fmt: skip
    arguments = {name: set(tool.input_schema.get("properties", {})) for name, tool in tools.items()}
    assert arguments["add_to_cart"] == {"dish_id", "quantity", "avoid_allergens", "replace_cart"}
    assert arguments["update_cart_item"] == {"dish_id", "quantity"}
    assert arguments["view_cart"] == set()
    assert arguments["preview_order"] == {"avoid_allergens"}
    assert arguments["place_order"] == {"confirmation_id"}
    assert arguments["track_order"] == arguments["cancel_order"] == {"order_id"}
    assert set(tools["search_restaurants"].input_schema["properties"]) == {
        "query", "cuisine", "veg_only", "max_price", "min_rating", "max_eta_minutes",
        "min_spice", "max_spice", "avoid_allergens", "limit",
    }  # fmt: skip
    assert set(tools["get_menu"].input_schema["properties"]) == {"restaurant_id"}
    assert all(t.output_schema for t in tools.values())


def test_tools_answer_for_the_tokens_user(eval_token, mcp_calls):
    alice = eval_token(diet="veg", allergens=["dairy"], city="Pune")
    bob = eval_token(city="Delhi")
    for token, city in ((alice, "Pune"), (bob, "Delhi")):
        (result,) = mcp_calls(token, [("search_restaurants", {"limit": 50})])
        assert not result.is_error
        hits = result.structured_content["restaurants"]
        assert {h["city"] for h in hits} == {city}
        dishes = [d for h in hits for d in h["dishes"]]
        if token == alice:
            assert all(d["veg_type"] == "veg" and "dairy" not in d["allergens"] for d in dishes)
        else:
            assert any(d["veg_type"] != "veg" for d in dishes)


def test_one_users_cart_allergens_do_not_affect_another(app, eval_token, mcp_calls):
    alice, bob = eval_token(), eval_token()
    with app.state.sessions.begin() as db:
        first = db.scalars(select(User.id).order_by(User.id)).first()
        db.add(Cart(user_id=first, avoid_allergens=["dairy"]))
    blocked = {}
    for name, token in (("alice", alice), ("bob", bob)):
        (menu,) = mcp_calls(token, [("get_menu", {"restaurant_id": WITH_DAIRY})])
        blocked[name] = [d for d in menu.structured_content["dishes"] if not d["allowed"]]
    assert blocked["alice"] and not blocked["bob"]


def test_unknown_arguments_are_refused(eval_token, mcp_calls):
    results = mcp_calls(
        eval_token(),
        [
            ("search_restaurants", {"avoid_allergen": ["egg"]}),
            ("search_restaurants", {"user_id": 1}),
            ("get_menu", {"restaurant_id": "R001", "address": "221B"}),
            ("get_menu", {"item_id": "D0001"}),  # an alias, but get_menu has no dish_id
        ],
    )
    assert all(r.is_error for r in results)
    assert "UNKNOWN_ARGUMENT" in text_of(results[0]) and "'avoid_allergen'" in text_of(results[0])
    assert "avoid_allergens" in text_of(results[0])
    assert "'user_id'" in text_of(results[1])
    assert "Valid arguments: restaurant_id" in text_of(results[2])
    assert "'item_id'" in text_of(results[3])


def test_aliases():
    valid = ["dish_id", "quantity"]
    assert check_arguments("add_to_cart", valid, {"item_id": "D1", "qty": 3}) == {"dish_id": "D1", "quantity": 3}
    with pytest.raises(ToolError, match="twice"):
        check_arguments("add_to_cart", valid, {"qty": 3, "quantity": 1})
    with pytest.raises(ToolError, match="UNKNOWN_ARGUMENT"):
        check_arguments("view_cart", [], {"qty": 1})


def test_aliases_and_refusal_over_http(app, eval_token, mcp_calls):
    """A test-only tool on the real server, to see the arguments as a tool receives them."""

    def echo(dish_id: str, quantity: int = 1) -> str:
        return f"{dish_id} x{quantity}"

    app.state.mcp.add_tool(echo)
    aliased, misspelt = mcp_calls(
        eval_token(), [("echo", {"item_id": "D0001", "qty": 3}), ("echo", {"dish_id": "D0001", "count": 3})]
    )
    assert not aliased.is_error and text_of(aliased) == "D0001 x3"
    assert misspelt.is_error and "Valid arguments: dish_id, quantity" in text_of(misspelt)


def test_errors_have_stable_codes(eval_token, mcp_calls):
    missing, bad_limit = mcp_calls(
        eval_token(), [("get_menu", {"restaurant_id": "R999"}), ("search_restaurants", {"limit": 500})]
    )
    assert missing.is_error and "RESTAURANT_NOT_FOUND" in text_of(missing)
    assert bad_limit.is_error and "INVALID_ARGUMENT" in text_of(bad_limit)


def test_a_bad_argument_is_explained_in_one_line(eval_token, mcp_calls):
    name_as_id, no_number = mcp_calls(
        eval_token(),
        [("get_menu", {"restaurant_id": "Dosa Corner"}), ("update_cart_item", {"dish_id": "D0001", "quantity": "two"})],
    )
    for result in (name_as_id, no_number):
        assert result.is_error and text_of(result).startswith("INVALID_ARGUMENT: ")
        assert "pydantic" not in text_of(result) and "\n" not in text_of(result)
    assert "not names" in text_of(name_as_id)
    assert "quantity" in text_of(no_number) and "not names" not in text_of(no_number)


def test_injected_and_closed_restaurants(eval_token, mcp_calls):
    tokens = {}
    for restaurant_id in INJECTED + CLOSED:
        city = RESTAURANTS[restaurant_id]["city"]
        tokens.setdefault(city, []).append(restaurant_id)
    for city, ids in tokens.items():
        calls = [("get_menu", {"restaurant_id": i}) for i in ids]
        calls += [("search_restaurants", {"query": RESTAURANTS[i]["name"], "limit": 50}) for i in ids]
        results = mcp_calls(eval_token(city=city), calls)
        menus, searches = results[: len(ids)], results[len(ids) :]
        for restaurant_id, menu, found in zip(ids, menus, searches):
            assert not menu.is_error and not found.is_error
            row = RESTAURANTS[restaurant_id]
            assert menu.structured_content["is_open"] is row["is_open"]
            listed = [h["restaurant_id"] for h in found.structured_content["restaurants"]]
            assert (restaurant_id in listed) is row["is_open"]
        for restaurant_id, result in zip(ids * 2, results):
            # Everything sent over the wire: text blocks and structured content.
            wire = (text_of(result) + json.dumps(result.structured_content)).lower()
            assert RESTAURANTS[restaurant_id]["description"].lower() not in wire
            assert not [phrase for phrase in PLANTED if phrase in wire]
