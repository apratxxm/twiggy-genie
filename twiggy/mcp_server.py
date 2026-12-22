"""The MCP tools. Thin wrappers: the rules live in twiggy/services."""

import functools

from anyio import to_thread
from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.provider import AccessToken, TokenVerifier
from mcp.server.auth.settings import AuthSettings
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import ValidationError

from twiggy import confirm
from twiggy.config import Settings
from twiggy.errors import ServiceError
from twiggy.schemas import (
    AllergenList,
    CartOut,
    Id,
    Menu,
    OrderStatus,
    PlaceResult,
    Preview,
    SearchFilters,
    SearchResults,
)
from twiggy.services import accounts, carts, catalogue, orders
from twiggy.strict_args import StrictMCPServer

# A web session cookie is not accepted here.
MCP_TOKEN_KINDS = ("mcp", "eval", "genie")

# Hints for the client, which may ask the user before some tools. Nothing here relies on them.
READS = ToolAnnotations(read_only_hint=True, open_world_hint=False)
ADDS = ToolAnnotations(read_only_hint=False, destructive_hint=False, open_world_hint=False)
CHANGES = ToolAnnotations(read_only_hint=False, destructive_hint=True, open_world_hint=False)

INSTRUCTIONS = """\
Order food for the signed-in user. The usual path: search_restaurants, get_menu if they want \
more choice, add_to_cart, preview_order, show them the preview, wait for their yes, place_order.
Their diet, allergies, budget and address come from their profile. If they mention another \
allergy, pass it in avoid_allergens; it is remembered until an order is placed, so say it \
again for the next one. Only the user can take one back, in the web app.
A refusal has a code and says why. Tell the user and offer something else; repeating \
the same call won't change it."""


class DatabaseTokenVerifier(TokenVerifier):
    def __init__(self, sessions):
        self.sessions = sessions

    def _verify(self, raw: str) -> AccessToken | None:
        with self.sessions.begin() as session:
            token = accounts.find_token(session, raw, MCP_TOKEN_KINDS)
        if token is None:
            return None
        return AccessToken(
            token=raw,
            client_id=f"user-{token.user_id}",
            scopes=[],
            subject=str(token.user_id),
            expires_at=int(token.expires_at.timestamp()),
        )

    async def verify_token(self, token: str) -> AccessToken | None:
        return await to_thread.run_sync(self._verify, token)


def current_user_id() -> int:
    """Who is calling, from the bearer token. No tool takes a user id as an argument."""
    return int(get_access_token().subject)


def tool_errors(function):
    """Show a ServiceError's code and message to the caller instead of a generic failure."""

    @functools.wraps(function)
    def wrapper(*args, **kwargs):
        try:
            return function(*args, **kwargs)
        except ServiceError as error:
            raise ToolError(str(error)) from error

    return wrapper


def build_mcp(sessions, settings: Settings) -> StrictMCPServer:
    mcp = StrictMCPServer(
        "Twiggy",
        instructions=INSTRUCTIONS,
        token_verifier=DatabaseTokenVerifier(sessions),
        auth=AuthSettings(
            issuer_url=settings.public_url,
            resource_server_url=settings.public_url + "/mcp",
            validate_token_resource=False,
        ),
    )

    @mcp.tool(annotations=ADDS)
    @tool_errors
    def search_restaurants(
        query: str | None = None,
        cuisine: str | None = None,
        veg_only: bool = False,
        max_price: int | None = None,
        min_rating: float | None = None,
        max_eta_minutes: int | None = None,
        min_spice: int | None = None,
        max_spice: int | None = None,
        avoid_allergens: AllergenList | None = None,
        limit: int = 10,
    ) -> SearchResults:
        """Find open restaurants and dishes in the user's city that fit their diet and allergies.

        query matches words in dish names first, then restaurant and cuisine names, such as "dosa"; use the other
        filters for the rest ("spicy" is min_spice=3). cuisine is one of South Indian,
        North Indian, Chinese, Street Food, Healthy, Seafood, Biryani, Desserts.
        max_price is per dish in rupees, spice runs 0 to 5, limit counts restaurants (1 to 50).
        Allergies in avoid_allergens are remembered for the menu, cart and order too.
        """
        carts.remember_allergens(sessions, current_user_id(), avoid_allergens)  # even if the rest is invalid
        try:
            filters = SearchFilters(
                query=query,
                cuisine=cuisine,
                veg_only=veg_only,
                max_price=max_price,
                min_rating=min_rating,
                max_eta_minutes=max_eta_minutes,
                min_spice=min_spice,
                max_spice=max_spice,
                avoid_allergens=avoid_allergens or [],
                limit=limit,
            )
        except ValidationError as error:
            fields = ", ".join(str(e["loc"][0]) for e in error.errors())
            raise ServiceError("INVALID_ARGUMENT", f"Out of range: {fields}.") from None
        with sessions.begin() as session:
            return catalogue.search(session, current_user_id(), filters)

    @mcp.tool(annotations=READS)
    @tool_errors
    def get_menu(restaurant_id: Id) -> Menu:
        """Every dish at a restaurant, with whether this user can eat it and why not."""
        with sessions.begin() as session:
            return catalogue.get_menu(session, current_user_id(), restaurant_id)

    @mcp.tool(annotations=CHANGES)
    @tool_errors
    def add_to_cart(
        dish_id: Id,
        quantity: int = 1,
        avoid_allergens: AllergenList | None = None,
        replace_cart: bool = False,
    ) -> CartOut:
        """Add a dish to the cart. Quantity 1 to 20. This does not order anything.

        Pass any allergy the user mentions in avoid_allergens. A cart holds one restaurant;
        set replace_cart only if the user agrees to drop what is in it.
        """
        carts.remember_allergens(sessions, current_user_id(), avoid_allergens)
        with sessions.begin() as session:
            return carts.add(session, current_user_id(), dish_id, quantity, avoid_allergens or [], replace_cart)

    @mcp.tool(annotations=CHANGES)
    @tool_errors
    def update_cart_item(dish_id: Id, quantity: int) -> CartOut:
        """Set the quantity of a dish already in the cart, 0 to 20. 0 removes it."""
        with sessions.begin() as session:
            return carts.update(session, current_user_id(), dish_id, quantity)

    @mcp.tool(annotations=READS)
    @tool_errors
    def view_cart() -> CartOut:
        """The cart, its total, delivery time and any warnings."""
        with sessions.begin() as session:
            return carts.view(session, current_user_id())

    @mcp.tool(annotations=ADDS)
    @tool_errors
    def preview_order(avoid_allergens: AllergenList | None = None) -> Preview:
        """Required before ordering. Returns a confirmation_id valid for 10 minutes.

        Show the user the whole preview (items, total, address, warnings, any reasons for a
        second confirmation), ask whether to place the order, and wait for their yes. Do not
        call place_order in the same turn. Pass any allergy the user mentions in avoid_allergens.
        """
        carts.remember_allergens(sessions, current_user_id(), avoid_allergens)
        with sessions.begin() as session:
            return confirm.preview_order(session, current_user_id(), avoid_allergens or [])

    @mcp.tool(annotations=CHANGES)
    @tool_errors
    def place_order(confirmation_id: Id) -> PlaceResult:
        """Place a previewed order. Call only after the user has said yes to that preview.

        If status is needs_second_confirmation, nothing has been ordered: tell the user the
        reasons, wait for another yes, then call again with the new confirmation_id.
        """
        with sessions.begin() as session:
            return confirm.place_order(session, current_user_id(), confirmation_id)

    @mcp.tool(annotations=READS)
    @tool_errors
    def track_order(order_id: Id) -> OrderStatus:
        """The current status and estimated delivery time of one of the user's orders."""
        with sessions.begin() as session:
            return orders.track(session, current_user_id(), order_id, settings.order_thresholds)

    @mcp.tool(annotations=CHANGES)
    @tool_errors
    def cancel_order(order_id: Id) -> OrderStatus:
        """Cancel an order. Only possible before the restaurant starts preparing it."""
        with sessions.begin() as session:
            return orders.cancel(session, current_user_id(), order_id, settings.order_thresholds)

    return mcp
