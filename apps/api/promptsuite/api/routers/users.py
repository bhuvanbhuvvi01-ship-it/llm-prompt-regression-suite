from datetime import UTC, datetime, timedelta

from fastapi import APIRouter
from sqlalchemy import func, select

from promptsuite.api.deps import Admin, CurrentUser, DbSession
from promptsuite.api.errors import bad_request, not_found
from promptsuite.api.models import ApiToken, Role, User
from promptsuite.api.schemas import RoleIn, TokenCreatedOut, TokenIn, TokenOut, UserOut
from promptsuite.api.security import hash_api_token, new_api_token

router = APIRouter(tags=["users"])


@router.get("/users")
def list_users(_: Admin, db: DbSession) -> dict[str, list[UserOut]]:
    return {"data": [UserOut.model_validate(u) for u in db.scalars(select(User).order_by(User.created_at)).all()]}


@router.patch("/users/{user_id}/role")
def change_role(user_id: str, body: RoleIn, _: Admin, db: DbSession) -> dict[str, UserOut]:
    user = db.get(User, user_id)
    if user is None:
        raise not_found("User")
    if user.role == Role.ADMIN and body.role != Role.ADMIN:
        others = db.scalar(select(func.count()).select_from(User).where(User.role == Role.ADMIN, User.id != user_id)) or 0
        if others == 0:
            raise bad_request("Cannot demote the last remaining admin")
    user.role = body.role
    db.commit()
    return {"user": UserOut.model_validate(user)}


@router.get("/tokens")
def list_tokens(user: CurrentUser, db: DbSession) -> dict[str, list[TokenOut]]:
    rows = db.scalars(select(ApiToken).where(ApiToken.user_id == user.id).order_by(ApiToken.created_at.desc())).all()
    return {"data": [TokenOut.model_validate(t) for t in rows]}


@router.post("/tokens", status_code=201)
def create_token(body: TokenIn, user: CurrentUser, db: DbSession) -> TokenCreatedOut:
    """Creates an API token for the CLI / CI. It carries the creating user's role. The secret is shown once."""
    active = db.scalar(select(func.count()).select_from(ApiToken).where(ApiToken.user_id == user.id, ApiToken.revoked_at.is_(None))) or 0
    if active >= 20:
        raise bad_request("You already have 20 active tokens; revoke one first")
    secret = new_api_token()
    token = ApiToken(
        user_id=user.id,
        name=body.name,
        token_hash=hash_api_token(secret),
        display_prefix=secret[:10],
        expires_at=datetime.now(UTC) + timedelta(days=body.expires_in_days) if body.expires_in_days else None,
    )
    db.add(token)
    db.commit()
    return TokenCreatedOut(token=secret, api_token=TokenOut.model_validate(token))


@router.delete("/tokens/{token_id}", status_code=204)
def revoke_token(token_id: str, user: CurrentUser, db: DbSession) -> None:
    token = db.get(ApiToken, token_id)
    if token is None or (token.user_id != user.id and user.role != Role.ADMIN):
        raise not_found("Token")
    if token.revoked_at is None:
        token.revoked_at = datetime.now(UTC)
        db.commit()
