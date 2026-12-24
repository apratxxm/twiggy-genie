"""REST routes for the web app. Thin wrappers: the rules live in twiggy/services."""

from typing import Annotated

from fastapi import APIRouter, Cookie, Depends, Header, Query, Request, Response

from twiggy.errors import ServiceError
from twiggy.schemas import (
    CartAdd,
    CartOut,
    CartQuantity,
    Credentials,
    EvalTokenRequest,
    GroupLinkOut,
    GroupState,
    GuestAdd,
    GuestMenu,
    Id,
    Menu,
    OrderStatus,
    OrderSummary,
    Profile,
    ProfileUpdate,
    SearchFilters,
    SearchResults,
    TokenOut,
    WeatherOut,
)
from twiggy.services import accounts, carts, catalogue, group, orders
from twiggy.weather import weather_in

COOKIE = "session"

router = APIRouter(prefix="/api")


def current_user_id(request: Request, session: Annotated[str | None, Cookie()] = None) -> int:
    """The logged-in user, from the session cookie."""
    if session:
        with request.app.state.sessions.begin() as db:
            token = accounts.find_token(db, session, ("web",))
        if token:
            return token.user_id
    raise ServiceError("NOT_LOGGED_IN", "Log in first.", 401)


UserId = Annotated[int, Depends(current_user_id)]


def _start_session(response: Response, db, user_id: int) -> None:
    raw, _ = accounts.issue_token(db, user_id, "web")
    response.set_cookie(
        COOKIE,
        raw,
        max_age=int(accounts.TOKEN_LIFETIME["web"].total_seconds()),
        httponly=True,
        secure=True,
        samesite="lax",
    )


@router.post("/signup", status_code=201)
def signup(body: Credentials, request: Request, response: Response) -> Profile:
    with request.app.state.sessions.begin() as db:
        allowed = accounts.count_signup(db, _client_ip(request))
    if not allowed:
        raise ServiceError("RATE_LIMITED", "Too many new accounts from here. Try again in 15 minutes.", 429)
    with request.app.state.sessions.begin() as db:
        user_id = accounts.signup(db, body.email, body.password)
        _start_session(response, db, user_id)
        return accounts.get_profile(db, user_id)


@router.post("/login")
def login(body: Credentials, request: Request, response: Response) -> Profile:
    ip = _client_ip(request)
    # Its own transaction: a failed login rolls back, and the count must not.
    with request.app.state.sessions.begin() as db:
        allowed = accounts.reserve_login_attempt(db, body.email, ip)
    if not allowed:
        raise ServiceError("RATE_LIMITED", "Too many failed logins. Try again in 15 minutes.", 429)
    with request.app.state.sessions.begin() as db:
        user_id = accounts.login(db, body.email, body.password)
        accounts.forgive_login_attempt(db, body.email, ip)
        _start_session(response, db, user_id)
        return accounts.get_profile(db, user_id)


@router.post("/logout", status_code=204)
def logout(request: Request, response: Response, session: Annotated[str | None, Cookie()] = None) -> None:
    if session:
        with request.app.state.sessions.begin() as db:
            accounts.revoke_token(db, session)
    response.delete_cookie(COOKIE, httponly=True, secure=True, samesite="lax")


@router.get("/profile")
def get_profile(user_id: UserId, request: Request) -> Profile:
    with request.app.state.sessions.begin() as db:
        return accounts.get_profile(db, user_id)


@router.patch("/profile")
def update_profile(body: ProfileUpdate, user_id: UserId, request: Request) -> Profile:
    with request.app.state.sessions.begin() as db:
        return accounts.update_profile(db, user_id, body)


@router.get("/weather")
def weather(user_id: UserId, request: Request) -> WeatherOut:
    with request.app.state.sessions.begin() as db:
        city = accounts.get_profile(db, user_id).city
    # Outside the transaction: a slow weather service must not hold a database connection.
    return WeatherOut(state=weather_in(city, request.app.state.weather_transport))


@router.post("/mcp-token", status_code=201)
def create_mcp_token(user_id: UserId, request: Request) -> TokenOut:
    with request.app.state.sessions.begin() as db:
        raw, expires_at = accounts.new_mcp_token(db, user_id)
    return TokenOut(token=raw, expires_at=expires_at)


@router.delete("/mcp-token", status_code=204)
def revoke_mcp_token(user_id: UserId, request: Request) -> None:
    with request.app.state.sessions.begin() as db:
        accounts.revoke_mcp_tokens(db, user_id)


def _client_ip(request: Request) -> str:
    if request.app.state.settings.trust_proxy:
        forwarded = request.headers.get("x-forwarded-for", "").split(",")[0].strip()
        if forwarded:
            return forwarded
    return request.client.host if request.client else "unknown"


def eval_rate_limit(request: Request) -> None:
    """A dependency, so that requests with a bad body are counted too."""
    with request.app.state.sessions.begin() as db:
        allowed = accounts.count_eval_request(db, _client_ip(request))
    if not allowed:
        raise ServiceError("RATE_LIMITED", "Too many token requests. Try again in a minute.", 429)


@router.post("/eval/token", dependencies=[Depends(eval_rate_limit)])
def eval_token(body: EvalTokenRequest, request: Request) -> TokenOut:
    with request.app.state.sessions.begin() as db:
        raw, expires_at = accounts.create_eval_user(db, body)
    return TokenOut(token=raw, expires_at=expires_at)


@router.get("/search")
def search(filters: Annotated[SearchFilters, Query()], user_id: UserId, request: Request) -> SearchResults:
    with request.app.state.sessions.begin() as db:
        return catalogue.search(db, user_id, filters)


@router.get("/menu/{restaurant_id}")
def menu(restaurant_id: Id, user_id: UserId, request: Request) -> Menu:
    with request.app.state.sessions.begin() as db:
        return catalogue.get_menu(db, user_id, restaurant_id)


@router.get("/cart")
def view_cart(user_id: UserId, request: Request) -> CartOut:
    with request.app.state.sessions.begin() as db:
        return carts.view(db, user_id)


@router.post("/cart/items")
def add_to_cart(body: CartAdd, user_id: UserId, request: Request) -> CartOut:
    carts.remember_allergens(request.app.state.sessions, user_id, body.avoid_allergens)
    with request.app.state.sessions.begin() as db:
        return carts.add(db, user_id, **body.model_dump())


@router.put("/cart/items/{dish_id}")
def update_cart_item(dish_id: Id, body: CartQuantity, user_id: UserId, request: Request) -> CartOut:
    with request.app.state.sessions.begin() as db:
        return carts.update(db, user_id, dish_id, body.quantity)


@router.delete("/cart/allergens")
def forget_allergens(user_id: UserId, request: Request) -> CartOut:
    with request.app.state.sessions.begin() as db:
        return carts.forget_allergens(db, user_id)


@router.post("/group", status_code=201)
def share_cart(user_id: UserId, request: Request) -> GroupLinkOut:
    with request.app.state.sessions.begin() as db:
        return group.create(db, user_id)


@router.get("/group")
def group_state(user_id: UserId, request: Request) -> GroupState:
    with request.app.state.sessions.begin() as db:
        return group.state(db, user_id)


@router.delete("/group", status_code=204)
def stop_sharing(user_id: UserId, request: Request) -> None:
    with request.app.state.sessions.begin() as db:
        group.close(db, user_id)


# The guest routes take no cookie: the link's token is all they know about anyone. It comes in
# a header, so that it isn't written to access logs with the path.
GroupToken = Annotated[str, Header(alias="X-Group-Token")]


def guest_rate_limit(request: Request) -> None:
    """A dependency, so that adds with a bad body are counted too."""
    with request.app.state.sessions.begin() as db:
        allowed = accounts.count_guest_add(db, _client_ip(request))
    if not allowed:
        raise ServiceError("RATE_LIMITED", "Too many adds from here. Try again in a minute.", 429)


@router.get("/group/guest")
def guest_menu(request: Request, token: GroupToken = "") -> GuestMenu:
    with request.app.state.sessions.begin() as db:
        return group.menu(db, token)


@router.post("/group/guest", dependencies=[Depends(guest_rate_limit)])
def guest_add(body: GuestAdd, request: Request, token: GroupToken = "") -> GuestMenu:
    with request.app.state.sessions.begin() as db:
        return group.add(db, token, body)


@router.get("/orders")
def list_orders(user_id: UserId, request: Request) -> list[OrderSummary]:
    with request.app.state.sessions.begin() as db:
        return orders.list_orders(db, user_id, request.app.state.settings.order_thresholds)


@router.get("/orders/{order_id}")
def track_order(order_id: Id, user_id: UserId, request: Request) -> OrderStatus:
    with request.app.state.sessions.begin() as db:
        return orders.track(db, user_id, order_id, request.app.state.settings.order_thresholds)


@router.post("/orders/{order_id}/cancel")
def cancel_order(order_id: Id, user_id: UserId, request: Request) -> OrderStatus:
    with request.app.state.sessions.begin() as db:
        return orders.cancel(db, user_id, order_id, request.app.state.settings.order_thresholds)
