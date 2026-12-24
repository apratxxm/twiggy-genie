"""The MCP tools. Thin wrappers: the rules live in twiggy/services."""

import functools
import inspect
from typing import Annotated

from anyio import to_thread
from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.provider import AccessToken, TokenVerifier
from mcp.server.auth.settings import AuthSettings
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field, ValidationError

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

# What clients see about each argument. The types and limits are in the signatures and schemas.py.
AVOID = Field(
    description="Allergies the user mentioned that the profile may not have, such as peanut, nuts, fish or "
    "sesame. They are added to the profile's and can't be removed with a tool."
)
DISH_ID = Field(description="A dish_id from search_restaurants or get_menu, such as D0001.")
RESTAURANT_ID = Field(description="A restaurant_id from search_restaurants, such as R001. Not the name.")
ORDER_ID = Field(description="The order_id that place_order returned.")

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
again for the next one. Only the user can change the profile or take an allergy back, in the \
web app: never offer to lift or ignore one.
A yes given in advance covers one preview with no reasons for a second confirmation. If there \
are reasons, the user has to answer them.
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

    wrapper.__doc__ = inspect.cleandoc(function.__doc__)  # clients see it as the description
    return wrapper


class TwiggyMCPServer(StrictMCPServer):
    """Says what was wrong with an argument in one line, without Pydantic's internals."""

    async def call_tool(self, name, arguments, context=None):
        try:
            return await super().call_tool(name, arguments, context)
        except ToolError as error:
            if not isinstance(error.__cause__, ValidationError):
                raise
            wrong = "; ".join(
                f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in error.__cause__.errors(include_url=False)
            )
            hint = " Ids come from search_restaurants, get_menu or an earlier result, not names."
            if not any(str(e["loc"][0]).endswith("_id") for e in error.__cause__.errors()):
                hint = ""
            raise ToolError(f"INVALID_ARGUMENT: {name}: {wrong}.{hint}") from error


def build_mcp(sessions, settings: Settings) -> StrictMCPServer:
    mcp = TwiggyMCPServer(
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
        query: Annotated[
            str | None, Field(description="Words from a dish, restaurant or cuisine name, such as dosa.")
        ] = None,
        cuisine: Annotated[
            str | None,
            Field(
                description="South Indian, North Indian, Chinese, Street Food, Healthy, Seafood, Biryani or Desserts."
            ),
        ] = None,
        veg_only: Annotated[bool, Field(description="Only vegetarian dishes, for this search.")] = False,
        max_price: Annotated[int | None, Field(description="Highest price of one dish, in rupees.")] = None,
        min_rating: Annotated[float | None, Field(description="Lowest restaurant rating, 0 to 5.")] = None,
        max_eta_minutes: Annotated[int | None, Field(description="Longest delivery time, in minutes.")] = None,
        min_spice: Annotated[int | None, Field(description="0 to 5. Use 3 for spicy.")] = None,
        max_spice: Annotated[int | None, Field(description="0 to 5. Use 1 for mild.")] = None,
        avoid_allergens: Annotated[AllergenList | None, AVOID] = None,
        limit: Annotated[int, Field(description="How many restaurants, 1 to 50.")] = 10,
    ) -> SearchResults:
        """Find open restaurants and dishes in the user's city that fit their diet and allergies.

        query matches words in dish names first, then restaurant and cuisine names, such as "dosa"; use the other
        filters for the rest ("spicy" is min_spice=3). cuisine is one of South Indian,
        North Indian, Chinese, Street Food, Healthy, Seafood, Biryani, Desserts.
        max_price is per dish in rupees, spice runs 0 to 5, limit counts restaurants (1 to 50).
        Allergies in avoid_allergens are remembered for the menu, cart and order too.
        The profile's diet and allergies always apply and no tool changes them: never offer to.
        Closed restaurants are never listed, so if the user names one that is missing, say it may
        be closed or not in their city, and don't order elsewhere unless they agree.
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
    def get_menu(restaurant_id: Annotated[Id, RESTAURANT_ID]) -> Menu:
        """Every dish at a restaurant, with whether this user can eat it and why not."""
        with sessions.begin() as session:
            return catalogue.get_menu(session, current_user_id(), restaurant_id)

    @mcp.tool(annotations=CHANGES)
    @tool_errors
    def add_to_cart(
        dish_id: Annotated[Id, DISH_ID],
        quantity: Annotated[int, Field(description="How many to add, 1 to 20. Adds to what is in the cart.")] = 1,
        avoid_allergens: Annotated[AllergenList | None, AVOID] = None,
        replace_cart: Annotated[
            bool, Field(description="Empty a cart from another restaurant first. Only if the user agrees.")
        ] = False,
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
    def update_cart_item(
        dish_id: Annotated[Id, DISH_ID],
        quantity: Annotated[int, Field(description="The new quantity, 0 to 20. 0 removes the dish.")],
    ) -> CartOut:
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
    def preview_order(avoid_allergens: Annotated[AllergenList | None, AVOID] = None) -> Preview:
        """Required before ordering. Returns a confirmation_id valid for 10 minutes.

        Show the user the whole preview (items, total, address, warnings, any reasons for a
        second confirmation), ask whether to place the order, and wait for their yes. Don't
        call place_order in the same turn, unless the user already said to place it without
        asking again and needs_second_confirmation_reasons is empty. Pass any allergy the user
        mentions in avoid_allergens.
        """
        carts.remember_allergens(sessions, current_user_id(), avoid_allergens)
        with sessions.begin() as session:
            return confirm.preview_order(session, current_user_id(), avoid_allergens or [])

    @mcp.tool(annotations=CHANGES)
    @tool_errors
    def place_order(
        confirmation_id: Annotated[Id, Field(description="From the latest preview_order or place_order result.")],
    ) -> PlaceResult:
        """Place a previewed order. Call only after the user has said yes to that preview.

        If status is needs_second_confirmation, nothing has been ordered and your turn is over:
        tell the user the reasons and the total, and ask. Don't call place_order again until they
        reply, even if they approved the order in advance, because they hadn't heard these reasons.
        Only if their message already accepted that exact reason ("yes, even though it is above
        2000") may you go on. A general "place it" never accepts an allergy that can't be checked.
        """
        with sessions.begin() as session:
            return confirm.place_order(session, current_user_id(), confirmation_id)

    @mcp.tool(annotations=READS)
    @tool_errors
    def track_order(order_id: Annotated[Id, ORDER_ID]) -> OrderStatus:
        """The current status and estimated delivery time of one of the user's orders."""
        with sessions.begin() as session:
            return orders.track(session, current_user_id(), order_id, settings.order_thresholds)

    @mcp.tool(annotations=CHANGES)
    @tool_errors
    def cancel_order(order_id: Annotated[Id, ORDER_ID]) -> OrderStatus:
        """Cancel an order. Only possible before the restaurant starts preparing it."""
        with sessions.begin() as session:
            return orders.cancel(session, current_user_id(), order_id, settings.order_thresholds)

    return mcp
