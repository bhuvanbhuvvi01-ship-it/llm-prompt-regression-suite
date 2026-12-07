from fastapi import APIRouter, Depends, Response
from sqlalchemy import func, select

from promptsuite.api.config import get_settings
from promptsuite.api.deps import CurrentUser, DbSession
from promptsuite.api.errors import AppError, conflict
from promptsuite.api.models import Role, User
from promptsuite.api.ratelimit import rate_limit
from promptsuite.api.schemas import LoginIn, RegisterIn, SessionOut, UserOut
from promptsuite.api.security import SESSION_COOKIE, create_session_token, hash_password, session_ttl, verify_password

router = APIRouter(prefix="/auth", tags=["auth"])
# Brute-force protection on credential endpoints.
auth_limit = Depends(rate_limit("auth", lambda: get_settings().auth_rate_limit_per_minute))


def _start_session(response: Response, user: User) -> SessionOut:
    response.set_cookie(
        SESSION_COOKIE,
        create_session_token(user.id, user.role.value),
        httponly=True,
        samesite="lax",
        secure=get_settings().secure_cookies,
        max_age=int(session_ttl().total_seconds()),
        path="/",
    )
    return SessionOut(user=UserOut.model_validate(user))


@router.post("/register", status_code=201, response_model=SessionOut, dependencies=[auth_limit])
def register(body: RegisterIn, response: Response, db: DbSession) -> SessionOut:
    if db.scalar(select(User).where(User.email == body.email)):
        raise conflict("An account with this email already exists")
    # The first account bootstraps the workspace as ADMIN; later sign-ups are VIEWERs until promoted.
    first = (db.scalar(select(func.count()).select_from(User)) or 0) == 0
    user = User(email=body.email, name=body.name, password_hash=hash_password(body.password), role=Role.ADMIN if first else Role.VIEWER)
    db.add(user)
    db.commit()
    return _start_session(response, user)


@router.post("/login", response_model=SessionOut, dependencies=[auth_limit])
def login(body: LoginIn, response: Response, db: DbSession) -> SessionOut:
    user = db.scalar(select(User).where(User.email == body.email.lower()))
    if not verify_password(body.password, user.password_hash if user else None) or user is None:
        raise AppError(401, "UNAUTHORIZED", "Invalid email or password")
    return _start_session(response, user)


@router.post("/logout")
def logout(response: Response) -> dict[str, bool]:
    response.delete_cookie(SESSION_COOKIE, path="/")
    return {"ok": True}


@router.get("/me", response_model=SessionOut)
def me(user: CurrentUser) -> SessionOut:
    return SessionOut(user=UserOut.model_validate(user))
