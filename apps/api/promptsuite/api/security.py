import hashlib
import secrets
from datetime import UTC, datetime, timedelta
from typing import Any

import bcrypt
import jwt

from promptsuite.api.config import get_settings

SESSION_COOKIE = "ps_session"
API_TOKEN_PREFIX = "pst_"  # noqa: S105 - a public prefix, not a secret
_ALGORITHM = "HS256"


def hash_password(password: str) -> str:
    # Cost 12 in real deployments; the minimum in the test suite keeps it fast.
    rounds = 4 if get_settings().environment == "test" else 12
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt(rounds=rounds)).decode()


# Compared against when an email is unknown, so login timing does not reveal which accounts exist.
_DUMMY_HASH = hash_password("timing-equaliser-not-a-real-password")


def verify_password(password: str, password_hash: str | None) -> bool:
    ok = bcrypt.checkpw(password.encode(), (password_hash or _DUMMY_HASH).encode())
    return ok and password_hash is not None


def session_ttl() -> timedelta:
    return timedelta(hours=get_settings().session_ttl_hours)


def create_session_token(user_id: str, role: str) -> str:
    now = datetime.now(UTC)
    payload = {"sub": user_id, "role": role, "iat": now, "exp": now + session_ttl(), "typ": "session"}
    return jwt.encode(payload, get_settings().jwt_secret, algorithm=_ALGORITHM)


def decode_session_token(token: str) -> dict[str, Any] | None:
    try:
        payload: dict[str, Any] = jwt.decode(token, get_settings().jwt_secret, algorithms=[_ALGORITHM], options={"require": ["exp", "sub"]})
    except jwt.PyJWTError:
        return None
    return payload if payload.get("typ") == "session" else None


def new_api_token() -> str:
    return API_TOKEN_PREFIX + secrets.token_urlsafe(32)


def hash_api_token(token: str) -> str:
    """API tokens are high-entropy random strings, so a fast hash is sufficient (and lookups stay O(1))."""
    return hashlib.sha256(token.encode()).hexdigest()
