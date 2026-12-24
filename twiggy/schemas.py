"""Typed inputs and outputs, shared by the REST routes and the MCP tools."""

import re
import unicodedata
from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator, model_validator

Diet = Literal["veg", "jain", "eggetarian", "nonveg"]
AllergenList = Annotated[list[Annotated[str, StringConstraints(max_length=40)]], Field(max_length=20)]
# Every id we make or load fits this. Refused here, odd characters never reach the database.
Id = Annotated[str, StringConstraints(strip_whitespace=True, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")]


class Input(BaseModel):
    # A misspelt field must not be dropped quietly: it might be the allergy.
    model_config = ConfigDict(extra="forbid")


class Credentials(Input):
    email: str = Field(max_length=254, pattern=r"^\s*[^@\s\x00]+@[^@\s\x00]+\.[^@\s\x00]+\s*$")
    password: str = Field(min_length=8, max_length=128)


class ProfileUpdate(Input):
    """Only the fields sent are changed."""

    diet: Diet | None = None
    allergens: AllergenList | None = None
    city: str | None = Field(None, max_length=60)
    address: str | None = Field(None, max_length=300, pattern=r"^[^\x00]*$")  # Postgres can't store a NUL
    lat: float | None = Field(None, ge=-90, le=90)
    lng: float | None = Field(None, ge=-180, le=180)
    budget: int | None = Field(None, ge=0, le=1_000_000)


class Profile(BaseModel):
    email: str | None
    diet: str
    allergens: list[str]
    unknown_allergens: list[str]
    city: str | None
    address: str | None
    lat: float | None
    lng: float | None
    budget: int | None


class EvalTokenRequest(BaseModel):
    """Fixed by the contest. Extra fields are ignored, unless one looks like a misspelt allergy."""

    diet: Diet
    allergens: AllergenList = []
    city: str = Field(max_length=60)
    budget: int | None = Field(None, ge=0, le=1_000_000)

    @model_validator(mode="before")
    @classmethod
    def refuse_misspelt_allergens(cls, body):
        if isinstance(body, dict):
            wrong = [name for name in body if "allerg" in str(name).lower() and name != "allergens"]
            if wrong:
                raise ValueError(f"Unknown field {wrong[0]!r}. Use 'allergens'.")
            if isinstance(body.get("diet"), str):
                body = {**body, "diet": body["diet"].strip().lower()}
            if "allergens" in body and body["allergens"] is None:
                body = {**body, "allergens": []}
        return body


class WeatherOut(BaseModel):
    state: Literal["rain", "hot", "cold"] | None


class TokenOut(BaseModel):
    token: str
    token_type: str = "bearer"
    expires_at: datetime


class SearchFilters(Input):
    query: str | None = Field(None, max_length=100)
    cuisine: str | None = Field(None, max_length=60)
    veg_only: bool = False
    max_price: int | None = Field(None, ge=0, le=1_000_000)
    min_rating: float | None = Field(None, ge=0, le=5)
    max_eta_minutes: int | None = Field(None, ge=0, le=1_000_000)
    min_spice: int | None = Field(None, ge=0, le=5)
    max_spice: int | None = Field(None, ge=0, le=5)
    avoid_allergens: AllergenList = []
    limit: int = Field(10, ge=1, le=50)


class DishOut(BaseModel):
    dish_id: str
    name: str
    price: int
    veg_type: str
    jain_friendly: bool
    spice_level: int
    allergens: list[str]
    rating: float
    eta_minutes: int | None


class MenuDish(DishOut):
    allowed: bool
    blocked_reason: str | None


class RestaurantOut(BaseModel):
    restaurant_id: str
    name: str
    cuisine: str
    city: str
    summary: str  # built by us; the dataset description is never sent
    rating: float
    price_band: int
    open_hours: str
    is_open: bool
    distance_km: float | None


class RestaurantHit(RestaurantOut):
    matching_dish_count: int
    dishes: list[DishOut]


class SearchResults(BaseModel):
    restaurants: list[RestaurantHit]
    notes: list[str]


class Menu(RestaurantOut):
    dishes: list[MenuDish]
    notes: list[str]


class CartAdd(Input):
    dish_id: Id
    quantity: int = Field(1, ge=1, le=20)
    avoid_allergens: AllergenList = []
    replace_cart: bool = False


class CartQuantity(Input):
    quantity: int = Field(ge=0, le=20)


class CartLine(BaseModel):
    dish_id: str
    name: str
    restaurant_name: str
    price: int
    quantity: int
    line_total: int
    blocked_reason: str | None


class CartOut(BaseModel):
    items: list[CartLine]
    total: int
    avoiding: list[str] = Field(description="Allergens avoided, from the profile and from this chat.")
    warnings: list[str]
    eta_minutes: int | None


class Preview(CartOut):
    address: str
    confirmation_id: str
    expires_at: datetime
    needs_second_confirmation_reasons: list[str] = Field(
        description="Empty, or why the user must say yes twice: ABOVE_2000 (total above 2000 rupees), "
        "ABOVE_BUDGET (above the profile's budget), UNVERIFIED_ALLERGEN (an allergy Twiggy can't check, "
        "and nobody checks, the restaurant included, so the food may contain it)."
    )


class PlaceResult(BaseModel):
    status: Literal["placed", "needs_second_confirmation"]
    order_id: str | None = None
    confirmation_id: str | None = None  # the new one, when a second yes is needed
    reasons: list[str] = Field(
        description="With needs_second_confirmation: ABOVE_2000, ABOVE_BUDGET or UNVERIFIED_ALLERGEN. "
        "Nothing is ordered until the user has heard them and said yes."
    )
    total: int


class OrderStatus(BaseModel):
    order_id: str
    status: str
    eta_minutes: int


class OrderSummary(OrderStatus):
    restaurant_name: str
    total: int
    placed_at: datetime


# Group orders. The guest models list every field a friend may see, and nothing about the host.


JOINERS = "\u200c\u200d"  # invisible; some Indian scripts need them inside a word


class GuestAdd(Input):
    name: str = Field(max_length=100)
    dish_id: Id
    quantity: int = Field(ge=1, le=20)

    @field_validator("name")
    @classmethod
    def plain_name(cls, name: str) -> str:
        """Letters and their marks in any script (Devanagari vowel signs are marks), and a little punctuation.

        A joiner must be inside a word, and marks can't pile up: they would draw over other lines.
        """
        name = name.strip(" ")
        # L is a letter, M a mark, J a joiner, P the punctuation we take, x anything else.
        kinds = "".join(
            "J" if c in JOINERS else "P" if c in " -'’" else kind if (kind := unicodedata.category(c)[0]) in "LM" else "x"
            for c in name
        )
        plain = re.fullmatch(r"(?:[LMP]|(?<=[LM])J(?=[LM]))+", kinds) and "MMMMM" not in kinds.replace("J", "")
        if not (len(name) <= 20 and "L" in kinds and plain):
            raise ValueError("Use a name of up to 20 letters.")
        return name


class GuestDish(BaseModel):
    dish_id: str
    name: str
    price: int
    veg_type: str
    allergens: list[str]


class GuestPick(BaseModel):
    guest_name: str
    dish_name: str
    quantity: int


class GuestMenu(BaseModel):
    restaurant_name: str
    dishes: list[GuestDish]
    picks: list[GuestPick]


class GroupLinkOut(BaseModel):
    token: str
    expires_at: datetime


class HostPick(BaseModel):
    dish_id: str
    guest_name: str
    quantity: int


class GroupState(BaseModel):
    status: Literal["none", "open", "expired"]
    expires_at: datetime | None
    picks: list[HostPick]
