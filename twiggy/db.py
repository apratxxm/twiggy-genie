"""Database connection. SQLite locally, Postgres (Neon) when deployed."""

from datetime import datetime, timezone

from sqlalchemy import DateTime, create_engine
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker
from sqlalchemy.types import TypeDecorator


class Base(DeclarativeBase):
    pass


class UTCDateTime(TypeDecorator):
    """SQLite forgets time zones; this always gives back an aware UTC time."""

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value, dialect):
        return None if value is None else value.astimezone(timezone.utc)

    def process_result_value(self, value: datetime | None, dialect):
        if value is None:
            return None
        # SQLite gives a naive UTC time; Postgres gives it in the connection's time zone.
        return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def make_sessions(url: str) -> sessionmaker:
    """Use as `with sessions.begin() as session:`; it commits, or rolls back on an error."""
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            url = "postgresql+psycopg://" + url.removeprefix(prefix)
    if url.startswith("postgresql"):
        # Neon's pooler hands each transaction to any server connection, so no prepared statements.
        connect_args = {"prepare_threshold": None}
    else:
        connect_args = {"timeout": 10}
    # hide_parameters keeps row data (restaurant descriptions included) out of error logs.
    engine = create_engine(url, connect_args=connect_args, pool_pre_ping=True, hide_parameters=True)
    return sessionmaker(engine, expire_on_commit=False)


def upsert_insert(session: Session, model):
    """An INSERT that supports on_conflict_do_update on both databases."""
    dialect = sqlite if session.get_bind().dialect.name == "sqlite" else postgresql
    return dialect.insert(model)
