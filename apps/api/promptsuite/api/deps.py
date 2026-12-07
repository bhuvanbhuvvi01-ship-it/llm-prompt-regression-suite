from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from promptsuite.api.db import get_db
from promptsuite.api.errors import AppError, forbidden
from promptsuite.api.models import ROLE_RANK, ApiToken, Role, User
from promptsuite.api.security import API_TOKEN_PREFIX, SESSION_COOKIE, decode_session_token, hash_api_token

DbSession = Annotated[Session, Depends(get_db)]


def _unauthorized() -> AppError:
    return AppError(401, "UNAUTHORIZED", "Authentication required")


def current_user(request: Request, db: DbSession) -> User:
    """Authenticates via `Authorization: Bearer <session JWT | pst_ API token>` or the httpOnly session cookie."""
    auth = request.headers.get("authorization", "")
    bearer = auth[7:].strip() if auth.lower().startswith("bearer ") else None
    if bearer and bearer.startswith(API_TOKEN_PREFIX):
        token = db.scalar(select(ApiToken).where(ApiToken.token_hash == hash_api_token(bearer)))
        now = datetime.now(UTC)
        if token is None or token.revoked_at is not None or (token.expires_at is not None and token.expires_at <= now):
            raise AppError(401, "UNAUTHORIZED", "Invalid, expired or revoked API token")
        if token.last_used_at is None or now - token.last_used_at > timedelta(minutes=1):
            token.last_used_at = now
            db.commit()
        request.state.auth = "token"
        return token.user
    raw = bearer or request.cookies.get(SESSION_COOKIE)
    payload = decode_session_token(raw) if raw else None
    if not payload:
        raise _unauthorized()
    user = db.get(User, payload.get("sub"))
    if user is None:
        raise _unauthorized()
    request.state.auth = "session"
    return user


CurrentUser = Annotated[User, Depends(current_user)]


def require_role(minimum: Role) -> Callable[[User], User]:
    """ADMIN ⊇ EDITOR ⊇ VIEWER. Roles are read from the database on every request, so changes apply immediately."""

    def dependency(user: CurrentUser) -> User:
        if ROLE_RANK[user.role] < ROLE_RANK[minimum]:
            raise forbidden(f"This action requires the {minimum.value} role")
        return user

    return dependency


Viewer = CurrentUser
Editor = Annotated[User, Depends(require_role(Role.EDITOR))]
Admin = Annotated[User, Depends(require_role(Role.ADMIN))]
