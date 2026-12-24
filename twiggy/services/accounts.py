"""Users, profiles and tokens."""

import hashlib
import secrets
from datetime import datetime, timedelta, timezone

from argon2 import PasswordHasher
from argon2.exceptions import VerificationError
from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError

from twiggy import rules
from twiggy.db import upsert_insert, utcnow
from twiggy.errors import ServiceError
from twiggy.geo import city_centre, normalise_city
from twiggy.models import Token, UsageCounter, User
from twiggy.schemas import EvalTokenRequest, Profile, ProfileUpdate

TOKEN_LIFETIME = {
    "web": timedelta(days=30),
    "mcp": timedelta(days=90),
    "eval": timedelta(days=60),
    "genie": timedelta(minutes=10),  # Genie's own, revoked at the end of each turn
}
EVAL_LIMIT_PER_MINUTE = 60
LOGIN_FAILURE_LIMIT = 10  # per email and IP
LOGIN_FAILURE_LIMIT_PER_IP = 100
SIGNUP_LIMIT_PER_IP = 60
GUEST_ADD_LIMIT_PER_MINUTE = 30
LOGIN_WINDOW = timedelta(minutes=15)

hasher = PasswordHasher()
# Checked when the email doesn't exist, so that login takes as long either way.
DUMMY_HASH = hasher.hash(secrets.token_hex())


def _sha256(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def issue_token(session, user_id: int, kind: str):
    """Return (raw token, expiry). Only the hash is stored."""
    raw = secrets.token_urlsafe(32)
    expires_at = utcnow() + TOKEN_LIFETIME[kind]
    session.add(Token(token_hash=_sha256(raw), user_id=user_id, kind=kind, expires_at=expires_at))
    return raw, expires_at


def find_token(session, raw: str, kinds: tuple[str, ...]) -> Token | None:
    """The token row if it exists, is one of `kinds`, and is neither expired nor revoked."""
    return session.scalar(
        select(Token).where(
            Token.token_hash == _sha256(raw),
            Token.kind.in_(kinds),
            Token.revoked_at.is_(None),
            Token.expires_at > utcnow(),
        )
    )


def revoke_token(session, raw: str) -> None:
    session.execute(update(Token).where(Token.token_hash == _sha256(raw)).values(revoked_at=utcnow()))


def revoke_mcp_tokens(session, user_id: int) -> None:
    session.execute(
        update(Token)
        .where(Token.user_id == user_id, Token.kind == "mcp", Token.revoked_at.is_(None))
        .values(revoked_at=utcnow())
    )


def new_mcp_token(session, user_id: int):
    """One live MCP token per user: making a new one revokes the old one."""
    session.get(User, user_id, with_for_update=True)  # two calls at once would each leave a live token
    revoke_mcp_tokens(session, user_id)
    return issue_token(session, user_id, "mcp")


def signup(session, email: str, password: str) -> int:
    user = User(email=email.strip().lower(), password_hash=hasher.hash(password))
    session.add(user)
    try:
        session.flush()
    except IntegrityError:
        raise ServiceError("EMAIL_TAKEN", "That email already has an account.", 409) from None
    return user.id


def login(session, email: str, password: str) -> int:
    user = session.scalar(select(User).where(User.email == email.strip().lower()))
    try:
        hasher.verify(user.password_hash if user else DUMMY_HASH, password)
    except VerificationError:
        raise ServiceError("BAD_LOGIN", "Wrong email or password.", 401) from None
    if user is None:
        raise ServiceError("BAD_LOGIN", "Wrong email or password.", 401)
    return user.id


def get_profile(session, user_id: int) -> Profile:
    user = session.get(User, user_id)
    return Profile.model_validate(user, from_attributes=True)


def _set_allergens(user: User, typed: list[str]) -> None:
    allergens = rules.normalise_allergens(typed)
    user.allergens = sorted(allergens.known)
    user.unknown_allergens = sorted(allergens.unverified)


def _city(name: str) -> str:
    city = normalise_city(name)
    if city is None:
        raise ServiceError("UNKNOWN_CITY", "We deliver in Bengaluru, Chennai, Delhi, Hyderabad, Mumbai and Pune.")
    return city


def update_profile(session, user_id: int, changes: ProfileUpdate) -> Profile:
    user = session.get(User, user_id)
    sent = changes.model_dump(exclude_unset=True)
    if ("lat" in sent or "lng" in sent) and (sent.get("lat") is None) != (sent.get("lng") is None):
        raise ServiceError("BAD_LOCATION", "Send lat and lng together.")
    if "diet" in sent:
        if sent["diet"] is None:
            raise ServiceError("BAD_DIET", "Diet can't be empty.")
        user.diet = sent["diet"]
    if "allergens" in sent:
        _set_allergens(user, sent["allergens"] or [])
    if "city" in sent:
        city = _city(sent["city"]) if sent["city"] else None
        if city != user.city:
            user.lat = user.lng = None  # the old point is in the old city
        user.city = city
    for field in ("address", "lat", "lng", "budget"):
        if field in sent:
            setattr(user, field, sent[field])
    session.flush()
    return get_profile(session, user_id)


def _count(session, key: str, window) -> int:
    """Add one to this key's counter for this window, drop its older windows, return the count."""
    insert = upsert_insert(session, UsageCounter).values(key=key, window_start=window, count=1)
    count = session.scalar(
        insert.on_conflict_do_update(
            index_elements=["key", "window_start"], set_={"count": UsageCounter.count + 1}
        ).returning(UsageCounter.count)
    )
    session.execute(delete(UsageCounter).where(UsageCounter.key == key, UsageCounter.window_start < window))
    return count


def count_eval_request(session, ip: str) -> bool:
    """Count this call. False means over the limit; the caller refuses after the count is committed."""
    window = utcnow().replace(second=0, microsecond=0)
    # Returns instead of raising, because raising would roll the count back.
    return _count(session, f"eval:{ip}", window) <= EVAL_LIMIT_PER_MINUTE


def count_signup(session, ip: str) -> bool:
    """Count this signup. False means over the limit."""
    return _count(session, f"signup:{ip}", _login_window()) <= SIGNUP_LIMIT_PER_IP


def count_guest_add(session, ip: str) -> bool:
    """Count one add through a shared link. False means over the limit."""
    window = utcnow().replace(second=0, microsecond=0)
    return _count(session, f"group:{ip}", window) <= GUEST_ADD_LIMIT_PER_MINUTE


def _today():
    return utcnow().replace(hour=0, minute=0, second=0, microsecond=0)


def count_chat_turn(session, user_id: int, ip: str, user_limit: int, ip_limit: int) -> bool:
    """Count one chat message against today's limits. False means over one of them."""
    if _count(session, f"chat:{user_id}", _today()) > user_limit:
        return False
    return _count(session, f"chat-ip:{ip}", _today()) <= ip_limit


def count_llm_call(session, limit: int) -> bool:
    """Count one model call against today's total for everyone. False means none are left."""
    return _count(session, "llm", _today()) <= limit


def _login_key(email: str, ip: str) -> str:
    return "login:" + _sha256(f"{email.strip().lower()}|{ip}")


def _login_window():
    seconds = int(LOGIN_WINDOW.total_seconds())
    return datetime.fromtimestamp(int(utcnow().timestamp()) // seconds * seconds, timezone.utc)


def reserve_login_attempt(session, email: str, ip: str) -> bool:
    """Count an attempt as failed before checking the password, so parallel guesses can't slip past.

    False means too many. Commit this before trying the password.
    """
    if _count(session, f"login-ip:{ip}", _login_window()) > LOGIN_FAILURE_LIMIT_PER_IP:
        return False
    return _count(session, _login_key(email, ip), _login_window()) <= LOGIN_FAILURE_LIMIT


def forgive_login_attempt(session, email: str, ip: str) -> None:
    """The password was right, so that attempt wasn't a failure."""
    # One at a time, in the same order as reserving them, so two logins can't deadlock.
    for key in (f"login-ip:{ip}", _login_key(email, ip)):
        session.execute(
            update(UsageCounter)
            .where(UsageCounter.key == key, UsageCounter.window_start == _login_window())
            .values(count=UsageCounter.count - 1)
        )


def create_eval_user(session, request: EvalTokenRequest):
    """Always a new user, never an existing one. Return (raw token, expiry)."""
    city = _city(request.city)
    centre = city_centre(session, city)
    if centre is None:
        raise ServiceError("NO_DATA", "The restaurant data isn't loaded.", 503)
    user = User(diet=request.diet, city=city, address=f"City centre, {city}", budget=request.budget)
    user.lat, user.lng = centre
    _set_allergens(user, request.allergens)
    session.add(user)
    session.flush()
    return issue_token(session, user.id, "eval")
