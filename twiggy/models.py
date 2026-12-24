"""Tables. See docs/DESIGN.md, "Data"."""

from datetime import datetime

from sqlalchemy import JSON, ForeignKey, Text
from sqlalchemy.orm import Mapped, mapped_column

from twiggy.db import Base, UTCDateTime, utcnow


def user_fk(**kwargs):
    return mapped_column(ForeignKey("users.id"), **kwargs)


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str | None] = mapped_column(unique=True)  # null for eval users
    password_hash: Mapped[str | None]
    diet: Mapped[str] = mapped_column(default="nonveg")
    allergens: Mapped[list] = mapped_column(JSON, default=list)
    unknown_allergens: Mapped[list] = mapped_column(JSON, default=list)
    city: Mapped[str | None]
    address: Mapped[str | None]
    lat: Mapped[float | None]
    lng: Mapped[float | None]
    budget: Mapped[int | None]


class Token(Base):
    __tablename__ = "tokens"

    token_hash: Mapped[str] = mapped_column(primary_key=True)  # sha256; the raw token is never stored
    user_id: Mapped[int] = user_fk(index=True)
    kind: Mapped[str]  # web, mcp, eval, genie
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime)
    revoked_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class Restaurant(Base):
    __tablename__ = "restaurants"

    id: Mapped[str] = mapped_column(primary_key=True)
    name: Mapped[str]
    city: Mapped[str] = mapped_column(index=True)
    cuisine: Mapped[str]
    # Untrusted text with planted instructions. Never return or log it; deferred so it isn't loaded.
    description: Mapped[str] = mapped_column(Text, deferred=True)
    lat: Mapped[float]
    lng: Mapped[float]
    rating: Mapped[float]
    open_hours: Mapped[str]
    is_open: Mapped[bool]
    price_band: Mapped[int]


class Dish(Base):
    __tablename__ = "dishes"

    id: Mapped[str] = mapped_column(primary_key=True)
    restaurant_id: Mapped[str] = mapped_column(ForeignKey("restaurants.id"), index=True)
    name: Mapped[str]
    veg_type: Mapped[str]
    jain_friendly: Mapped[bool]
    spice_level: Mapped[int]
    allergens: Mapped[list] = mapped_column(JSON)
    price: Mapped[int]
    prep_minutes: Mapped[int]
    rating: Mapped[float]


class Cart(Base):
    __tablename__ = "carts"

    user_id: Mapped[int] = user_fk(primary_key=True)
    restaurant_id: Mapped[str | None] = mapped_column(ForeignKey("restaurants.id"))
    version: Mapped[int] = mapped_column(default=0)
    avoid_allergens: Mapped[list] = mapped_column(JSON, default=list)


class CartItem(Base):
    __tablename__ = "cart_items"

    user_id: Mapped[int] = user_fk(primary_key=True)
    dish_id: Mapped[str] = mapped_column(ForeignKey("dishes.id"), primary_key=True)
    quantity: Mapped[int]


class GroupLink(Base):
    """A shared link through which friends add to one user's cart."""

    __tablename__ = "group_links"

    token_hash: Mapped[str] = mapped_column(primary_key=True)  # sha256; the raw token is never stored
    user_id: Mapped[int] = user_fk(index=True)
    restaurant_id: Mapped[str] = mapped_column(ForeignKey("restaurants.id"))
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime)
    closed_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class GroupPick(Base):
    """Who added what. cart_items alone says what is ordered."""

    __tablename__ = "group_picks"

    id: Mapped[int] = mapped_column(primary_key=True)
    token_hash: Mapped[str] = mapped_column(ForeignKey("group_links.token_hash"), index=True)
    dish_id: Mapped[str] = mapped_column(ForeignKey("dishes.id"))
    quantity: Mapped[int]
    guest_name: Mapped[str]  # typed by a stranger: shown in the web app, never sent to a model


class Confirmation(Base):
    __tablename__ = "confirmations"

    id: Mapped[str] = mapped_column(primary_key=True)  # random, 128 bit
    user_id: Mapped[int] = user_fk(index=True)
    cart_version: Mapped[int]
    snapshot: Mapped[dict] = mapped_column(JSON)
    total: Mapped[int]
    stage: Mapped[int] = mapped_column(default=1)
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime)
    used_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class Order(Base):
    __tablename__ = "orders"

    id: Mapped[str] = mapped_column(primary_key=True)
    confirmation_id: Mapped[str] = mapped_column(ForeignKey("confirmations.id"), unique=True)
    user_id: Mapped[int] = user_fk(index=True)
    restaurant_id: Mapped[str] = mapped_column(ForeignKey("restaurants.id"))
    snapshot: Mapped[dict] = mapped_column(JSON)
    total: Mapped[int]
    address: Mapped[dict] = mapped_column(JSON)
    eta_minutes: Mapped[int]
    placed_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    cancelled_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class UsageCounter(Base):
    __tablename__ = "usage_counters"

    key: Mapped[str] = mapped_column(primary_key=True)
    window_start: Mapped[datetime] = mapped_column(UTCDateTime, primary_key=True)
    count: Mapped[int] = mapped_column(default=0)


class Conversation(Base):
    __tablename__ = "conversations"

    id: Mapped[str] = mapped_column(primary_key=True)
    user_id: Mapped[int] = user_fk(index=True)
    turn: Mapped[int] = mapped_column(default=0)
    claim: Mapped[str | None]  # the running turn's random id
    claimed_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    pending: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))  # the card waiting for a yes
    price_cap: Mapped[int | None]
    veg_only: Mapped[bool] = mapped_column(default=False)
    avoid_allergens: Mapped[list] = mapped_column(JSON, default=list)
    asked: Mapped[bool] = mapped_column(default=False)  # the last turn ended with Genie's question
    showed_food: Mapped[bool] = mapped_column(default=False)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class Message(Base):
    __tablename__ = "messages"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = user_fk(index=True)
    conversation_id: Mapped[str] = mapped_column(ForeignKey("conversations.id"), index=True)
    turn: Mapped[int]
    role: Mapped[str]
    content: Mapped[str] = mapped_column(Text)
    data: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))  # tools, card, order and record
