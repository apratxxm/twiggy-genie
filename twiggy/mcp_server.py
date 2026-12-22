"""The MCP tools. Thin wrappers: the rules live in twiggy/services."""

import functools

from anyio import to_thread
from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.provider import AccessToken, TokenVerifier
from mcp.server.auth.settings import AuthSettings
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import ValidationError

from twiggy.config import Settings
from twiggy.errors import ServiceError
from twiggy.schemas import AllergenList, Menu, SearchFilters, SearchResults
from twiggy.services import accounts, catalogue
from twiggy.strict_args import StrictMCPServer

# A web session cookie is not accepted here.
MCP_TOKEN_KINDS = ("mcp", "eval", "genie")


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
        token_verifier=DatabaseTokenVerifier(sessions),
        auth=AuthSettings(
            issuer_url=settings.public_url,
            resource_server_url=settings.public_url + "/mcp",
            validate_token_resource=False,
        ),
    )

    @mcp.tool()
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

        max_price is per dish in rupees, spice runs 0 to 5, limit counts restaurants (1 to 50).
        """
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

    @mcp.tool()
    @tool_errors
    def get_menu(restaurant_id: str) -> Menu:
        """Every dish at a restaurant, with whether this user can eat it and why not."""
        with sessions.begin() as session:
            return catalogue.get_menu(session, current_user_id(), restaurant_id)

    return mcp
