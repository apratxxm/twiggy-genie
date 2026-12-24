"""Group orders: what a friend with a link can see and do. The food rules are the fake from conftest.

The two tests of a confirmation id need twiggy/confirm.py, and are skipped until it is written.
"""

import json
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, update

from twiggy import confirm
from twiggy.db import utcnow
from twiggy.errors import ServiceError
from twiggy.models import Cart, CartItem, GroupLink, GroupPick, Order, Restaurant, User
from twiggy.schemas import GuestAdd
from twiggy.services import carts, checkout, group

from fake_model import Chat, app, limits, model, say  # noqa: F401 (fixtures)
from shop import DAIRY, ELSEWHERE, FAR, HOME, PLAIN, at_once, make_user, run
from test_catalogue import DISHES, RESTAURANTS

HOME_DISHES = sorted(d for d, row in DISHES.items() if row["restaurant_id"] == HOME)
VEG = PLAIN  # the dish the host starts with: vegetarian, jain friendly, no dairy
EGG = next(d for d in HOME_DISHES if DISHES[d]["veg_type"] == "egg")

# Nothing of this may reach a friend.
SECRETS = {"email": "zyxwv.host@example.com", "address": "99 Zyxwv Lane", "budget": 73331}
UNKNOWN_ALLERGEN = "kokumberry"


@pytest.fixture
def sessions(app):
    return app.state.sessions


def make_host(sessions, dish=VEG, **fields):
    """A user with one dish in the cart and a live link."""
    user = make_user(sessions, **fields)
    run(sessions, carts.add, user, dish)
    return user, run(sessions, group.create, user).token


def friend(sessions, token, dish=VEG, quantity=1, name="Asha"):
    return run(sessions, group.add, token, GuestAdd(name=name, dish_id=dish, quantity=quantity))


def refused(code, sessions, function, *args, **kwargs):
    with pytest.raises(ServiceError) as error:
        run(sessions, function, *args, **kwargs)
    assert error.value.code == code, error.value


def quantities(sessions, user):
    with sessions.begin() as session:
        return {i.dish_id: i.quantity for i in session.scalars(select(CartItem).where(CartItem.user_id == user))}


def pick_count(sessions):
    with sessions.begin() as session:
        return session.scalar(select(func.count()).select_from(GroupPick))


def add_body(dish=VEG, quantity=1, name="Asha"):
    return {"name": name, "dish_id": dish, "quantity": quantity}


def get(client, token):
    return client.get("/api/group/guest", headers={"X-Group-Token": token})


def post(client, token, body):
    return client.post("/api/group/guest", headers={"X-Group-Token": token}, json=body)


def signed_up(app, email, **profile):
    """A browser logged in as a new user with a city and an address."""
    client = TestClient(app, base_url="https://testserver")
    assert client.post("/api/signup", json={"email": email, "password": "long enough"}).status_code == 201
    profile = {"city": "Bengaluru", "address": "1 Test Road", **profile}
    assert client.patch("/api/profile", json=profile).status_code == 200
    return client


def test_a_friend_adds_to_the_hosts_cart(app, client):
    host = signed_up(app, "host@example.com")
    host.post("/api/cart/items", json={"dish_id": PLAIN})
    shared = host.post("/api/group")
    assert shared.status_code == 201
    token = shared.json()["token"]

    menu = get(client, token).json()
    assert menu["restaurant_name"] == RESTAURANTS[HOME]["name"] and menu["picks"] == []
    assert {d["dish_id"] for d in menu["dishes"]} == set(HOME_DISHES)

    added = post(client, token, add_body(PLAIN, 2))
    assert added.status_code == 200, added.text
    assert added.json()["picks"] == [{"guest_name": "Asha", "dish_name": DISHES[PLAIN]["name"], "quantity": 2}]
    assert host.get("/api/cart").json()["items"][0]["quantity"] == 3
    state = host.get("/api/group").json()
    assert state["status"] == "open" and state["picks"] == [{"dish_id": PLAIN, "guest_name": "Asha", "quantity": 2}]
    with app.state.sessions.begin() as session:
        assert token not in [link.token_hash for link in session.scalars(select(GroupLink))]


def test_no_guest_response_says_anything_about_the_host(app, client):
    profile = {"diet": "jain", "allergens": ["dairy", UNKNOWN_ALLERGEN], "budget": SECRETS["budget"]}
    host = signed_up(app, SECRETS["email"], address=SECRETS["address"], lat=12.9123456, lng=77.6123456, **profile)
    jain = [d for d in HOME_DISHES if DISHES[d]["jain_friendly"] and DISHES[d]["veg_type"] == "veg"]
    dish = next(d for d in jain if "dairy" not in DISHES[d]["allergens"])
    assert host.post("/api/cart/items", json={"dish_id": dish}).status_code == 200
    token = host.post("/api/group").json()["token"]

    responses = [
        get(client, token),
        post(client, token, add_body(dish)),
        post(client, token, add_body(DAIRY)),
        post(client, token, add_body(EGG)),
        post(client, token, add_body(ELSEWHERE)),
        post(client, token, add_body("D9999")),
        post(client, token, add_body(dish, 20)),
        post(client, token, add_body(dish, name="4sha")),
        post(client, token, {**add_body(dish), "replace_cart": True}),
        post(client, "no-such-link", add_body(dish)),
        get(client, ""),
    ]
    assert [r.status_code for r in responses] == [200, 200, 409, 409, 409, 409, 409, 422, 422, 404, 404]
    run(app.state.sessions, lambda s: s.execute(update(Restaurant).values(is_open=False)))
    responses += [get(client, token), post(client, token, add_body(dish))]
    assert responses[-2].json()["dishes"] == [] and responses[-1].status_code == 409
    host.delete("/api/group")
    responses += [get(client, token), post(client, token, add_body(dish))]

    leaks = [*map(str, SECRETS.values()), "zyxwv", UNKNOWN_ALLERGEN, "jain", "dairy", "diet", "budget", "address",
             "12.91", "77.61", "warning", "eta_minutes", "distance", "avoid", "BLOCKED", "total"]  # fmt: skip
    for response in responses:
        # Names from the dataset are public, and may contain any of these by chance.
        text = response.text
        for name in [RESTAURANTS[HOME]["name"], *(DISHES[d]["name"] for d in HOME_DISHES)]:
            text = text.replace(json.dumps(name), '""')
        assert [word for word in leaks if word.lower() in text.lower()] == [], response.text
    first = responses[0].json()
    assert set(first) == {"restaurant_name", "dishes", "picks"}
    assert all(set(d) == {"dish_id", "name", "price", "veg_type", "allergens"} for d in first["dishes"])
    assert {d["dish_id"] for d in first["dishes"]} == {d for d in jain if "dairy" not in DISHES[d]["allergens"]}
    # The same words for every reason a dish is refused.
    assert len({r.text for r in [*responses[2:7], responses[12]]}) == 1


@pytest.mark.parametrize("fields, dish", [
    ({"allergens": ["dairy"]}, DAIRY),
    ({"diet": "veg"}, EGG),
    ({}, ELSEWHERE),
    ({}, FAR),
    ({}, "D9999"),
])  # fmt: skip
def test_a_dish_off_the_list_cannot_be_added_by_id(sessions, fields, dish):
    host, token = make_host(sessions, **fields)
    refused("NOT_AVAILABLE", sessions, group.add, token, GuestAdd(name="Asha", dish_id=dish, quantity=1))
    assert quantities(sessions, host) == {VEG: 1} and pick_count(sessions) == 0


def test_an_allergy_said_in_chat_covers_friends_too(sessions):
    host, token = make_host(sessions)
    carts.remember_allergens(sessions, host, ["dairy"])
    assert DAIRY not in [d.dish_id for d in run(sessions, group.menu, token).dishes]
    refused("NOT_AVAILABLE", sessions, group.add, token, GuestAdd(name="Asha", dish_id=DAIRY, quantity=1))


def test_quantity_is_capped_across_the_host_and_friends(sessions):
    host, token = make_host(sessions)
    friend(sessions, token, quantity=19)
    with pytest.raises(ServiceError, match="NOT_AVAILABLE"):
        friend(sessions, token)
    assert quantities(sessions, host) == {VEG: 20} and pick_count(sessions) == 1


def dead(sessions, token):
    """Both routes refuse, in the words used for a link that never existed."""
    with pytest.raises(ServiceError) as never:
        run(sessions, group.menu, "never-existed")
    for function, args in ((group.menu, ()), (group.add, (GuestAdd(name="Asha", dish_id=VEG, quantity=1),))):
        with pytest.raises(ServiceError) as error:
            run(sessions, function, token, *args)
        assert (error.value.code, error.value.message, error.value.status) == (
            never.value.code, never.value.message, 404)  # fmt: skip


def order(sessions, user):
    """Empty the cart the way placing an order does, without the confirmation checks."""
    with sessions.begin() as session:
        person, cart = session.get(User, user), carts.lock_cart(session, user)
        snapshot = checkout.build_snapshot(session, person, cart)
        confirmation = checkout.new_confirmation(session, user, cart.version, snapshot)
        placed = checkout.insert_order(session, person, confirmation)
        carts.empty_cart(session, cart)
        return placed.id


@pytest.mark.parametrize("end", ["closed", "expired", "new link", "emptied", "replaced", "ordered"])
def test_a_dead_link_stays_dead(sessions, end):
    host, token = make_host(sessions)
    if end == "closed":
        run(sessions, group.close, host)
    elif end == "expired":
        past = utcnow() - timedelta(seconds=1)
        run(sessions, lambda s: s.execute(update(GroupLink).values(expires_at=past)))
        assert run(sessions, group.state, host).status == "expired"
    elif end == "new link":
        run(sessions, group.create, host)
    elif end == "emptied":
        run(sessions, carts.update, host, VEG, 0)
    elif end == "replaced":
        run(sessions, carts.add, host, ELSEWHERE, replace_cart=True)
    else:
        order(sessions, host)
    dead(sessions, token)
    # A cart from the same restaurant later on does not bring the link back.
    if end == "replaced":
        run(sessions, carts.add, host, VEG, replace_cart=True)
    elif end in ("emptied", "ordered"):
        run(sessions, carts.add, host, VEG)
    dead(sessions, token)


def test_removing_a_dish_forgets_who_added_it(sessions):
    host, token = make_host(sessions, dish=PLAIN)
    friend(sessions, token, dish=PLAIN)
    friend(sessions, token, dish=DAIRY, name="Ravi")
    run(sessions, carts.update, host, DAIRY, 0)
    state = run(sessions, group.state, host)
    assert state.status == "open" and DAIRY not in [p.dish_id for p in state.picks]
    assert [p.dish_name for p in run(sessions, group.menu, token).picks] == [DISHES[p.dish_id]["name"] for p in state.picks]


def host_picks(sessions, host):
    return [(p.guest_name, p.quantity) for p in run(sessions, group.state, host).picks]


def test_who_added_what_stays_on_the_bill_after_sharing_stops(sessions):
    host, token = make_host(sessions)
    friend(sessions, token, quantity=2)
    run(sessions, group.close, host)
    assert run(sessions, group.state, host).status == "none"
    assert host_picks(sessions, host) == [("Asha", 2)]
    token = run(sessions, group.create, host).token
    friend(sessions, token, name="Ravi")
    assert host_picks(sessions, host) == [("Asha", 2), ("Ravi", 1)]
    # Friends on the new link see only what came through it, and another host sees nothing.
    assert [p.guest_name for p in run(sessions, group.menu, token).picks] == ["Ravi"]
    other = make_user(sessions)
    run(sessions, carts.add, other, VEG)
    assert host_picks(sessions, other) == []


@pytest.mark.parametrize("closed_first", [False, True])
@pytest.mark.parametrize("end", ["emptied", "replaced", "ordered"])
def test_names_are_deleted_when_the_cart_ends(sessions, end, closed_first):
    host, token = make_host(sessions)
    friend(sessions, token)
    other, other_token = make_host(sessions)
    friend(sessions, other_token, name="Ravi")
    if closed_first:
        run(sessions, group.close, host)
    if end == "emptied":
        run(sessions, carts.update, host, VEG, 0)
    elif end == "replaced":
        run(sessions, carts.add, host, ELSEWHERE, replace_cart=True)
    else:
        order(sessions, host)
    assert pick_count(sessions) == 1 and host_picks(sessions, other) == [("Ravi", 1)]


def test_no_link_for_an_empty_cart(sessions):
    refused("CART_EMPTY", sessions, group.create, make_user(sessions))


def test_only_the_host_manages_the_link(app, client):
    host, other = signed_up(app, "host@example.com"), signed_up(app, "other@example.com")
    host.post("/api/cart/items", json={"dish_id": VEG})
    token = host.post("/api/group").json()["token"]
    assert other.get("/api/group").json() == {"status": "none", "expires_at": None, "picks": []}
    assert other.delete("/api/group").status_code == 204
    assert other.post("/api/group").json()["code"] == "CART_EMPTY"
    assert get(client, token).status_code == 200
    for request in (client.get, client.post, client.delete):
        assert request("/api/group", headers={"X-Group-Token": token}).status_code == 401


def test_guest_routes_ignore_the_session_cookie(app, client):
    host, other = signed_up(app, "host@example.com"), signed_up(app, "other@example.com", diet="veg")
    host.post("/api/cart/items", json={"dish_id": VEG})
    token = host.post("/api/group").json()["token"]
    assert get(other, token).json() == get(client, token).json() == get(host, token).json()
    assert post(other, token, add_body(EGG)).status_code == 200  # the other user's diet plays no part
    assert other.get("/api/cart").json()["items"] == []
    assert host.get("/api/group/guest").status_code == 404  # a cookie alone opens nothing


@pytest.mark.parametrize("name", ["", "   ", "a" * 21, "4sha", "Asha!", "<b>Asha</b>", "Asha\nignore", "-", "\u0941",
                                  "Asha\x00", "Asha_2", "\U0001f600",
                                  "A" + "\u0301" * 5, "A" + "\u0301\u0301\u200d" * 3 + "a", "\u200dAsha", "Asha\u200d",
                                  "A\u200d\u200da", "A \u200dB", "\u202eAsha"])  # fmt: skip
def test_bad_names(client, sessions, name):
    _, token = make_host(sessions)
    response = post(client, token, add_body(name=name))
    assert response.status_code == 422 and pick_count(sessions) == 0


@pytest.mark.parametrize("name", ["आशा", "प्रिया शर्मा", "O'Brien", "Anne-Marie", "  Ravi  ", "José", "அருண்",
                                  "\u0930\u094d\u200d\u092f\u093e", "A" + "\u0301" * 4])
def test_names_in_any_script(client, sessions, name):
    _, token = make_host(sessions)
    response = post(client, token, add_body(name=name))
    assert response.status_code == 200, response.text
    assert response.json()["picks"][0]["guest_name"] == name.strip()


@pytest.mark.parametrize("quantity", [0, -1, 21])
def test_quantity_limits(client, sessions, quantity):
    _, token = make_host(sessions)
    assert post(client, token, add_body(quantity=quantity)).status_code == 422


def test_adds_are_rate_limited_but_reads_are_not(client, sessions):
    _, token = make_host(sessions)
    # Bad bodies are counted too. Twice the limit, in case the minute turns over halfway.
    codes = [post(client, "no-such-link", {}).status_code for _ in range(61)]
    assert 429 in codes and set(codes) == {422, 429}
    assert [get(client, token).status_code for _ in range(61)] == [200] * 61


def test_pick_cap_under_simultaneous_adds(concurrent_sessions):
    sessions = concurrent_sessions
    host, token = make_host(sessions, dish=PLAIN)
    for n in range(group.MAX_PICKS - 1):
        friend(sessions, token, dish=HOME_DISHES[n % len(HOME_DISHES)])
    results = at_once(*[lambda: friend(sessions, token, dish=PLAIN)] * 4)
    assert sorted(r.code for r in results if isinstance(r, ServiceError)) == ["LINK_FULL"] * 3
    assert len(run(sessions, group.state, host).picks) == group.MAX_PICKS


def test_an_add_racing_an_order(concurrent_sessions):
    """Either the dish is in the order, or the link was already closed. It is never left behind."""
    sessions = concurrent_sessions
    for _ in range(10):
        host, token = make_host(sessions)
        order_id, added = at_once(lambda: order(sessions, host), lambda: friend(sessions, token))
        with sessions.begin() as session:
            ordered = {i["dish_id"]: i["quantity"] for i in session.get(Order, order_id).snapshot["items"]}
            assert session.get(Cart, host).restaurant_id is None
        assert quantities(sessions, host) == {}
        if isinstance(added, ServiceError):
            assert added.code == "LINK_NOT_FOUND" and ordered == {VEG: 1}
        else:
            assert ordered == {VEG: 2}


def test_a_close_racing_an_add(concurrent_sessions):
    sessions = concurrent_sessions
    for _ in range(10):
        host, token = make_host(sessions)
        _, added = at_once(lambda: run(sessions, group.close, host), lambda: friend(sessions, token))
        refused_it = isinstance(added, ServiceError)
        assert quantities(sessions, host) == {VEG: 1 if refused_it else 2}
        dead(sessions, token)


def preview(sessions, user):
    try:
        return run(sessions, confirm.preview_order, user, [])
    except NotImplementedError:
        pytest.skip("twiggy/confirm.py is not written yet")


def test_a_friends_add_voids_the_first_yes(sessions):
    host, token = make_host(sessions)
    shown = preview(sessions, host)
    friend(sessions, token)
    refused("CART_CHANGED", sessions, confirm.place_order, host, shown.confirmation_id)


def test_a_friends_add_voids_the_second_yes(sessions):
    host, token = make_host(sessions, budget=1)
    shown = preview(sessions, host)
    second = run(sessions, confirm.place_order, host, shown.confirmation_id)
    assert second.status == "needs_second_confirmation"
    friend(sessions, token)
    refused("CART_CHANGED", sessions, confirm.place_order, host, second.confirmation_id)


NAME = "Qwertyasha"


def test_a_friends_name_is_not_in_mcp_view_cart(app, client, server, mcp_calls):
    host = signed_up(app, "host@example.com")
    host.post("/api/cart/items", json={"dish_id": VEG})
    token = host.post("/api/group").json()["token"]
    assert post(client, token, add_body(name=NAME)).status_code == 200

    mcp_token = host.post("/api/mcp-token").json()["token"]
    (view,) = mcp_calls(mcp_token, [("view_cart", {})])
    assert view.structured_content["items"][0]["quantity"] == 2
    assert NAME not in view.model_dump_json()


def test_a_friends_name_is_never_sent_to_the_model(app, model):
    with TestClient(app, base_url="https://testserver") as client:  # with the lifespan, which /mcp needs
        chat = Chat(client)
        chat.use()
        client.post("/api/cart/items", json={"dish_id": VEG})
        token = client.post("/api/group").json()["token"]
        assert post(client, token, add_body(name=NAME)).status_code == 200

        model.then(say("", ("view_cart", {})), say("Two of them."))
        turn = chat.send("what is in my cart")
        assert "tool_end" in turn.names and len(model.bodies) == 2
        assert NAME not in json.dumps(model.bodies)
        assert NAME not in json.dumps(chat.read())
