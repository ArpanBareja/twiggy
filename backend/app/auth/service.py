"""User and token operations, shared by the REST API and the MCP auth layer."""

import secrets
import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth.security import (
    hash_api_token,
    hash_password,
    new_api_token,
    verify_password,
)
from app.db import as_utc, utcnow
from app.domain.errors import Conflict, DomainError, NotFound
from app.domain.localities import CITY_CENTRE, find_locality
from app.models import ApiToken, User


def create_user(
    db: Session,
    *,
    email: str,
    password: str | None,
    name: str = "",
    diet: str = "nonveg",
    allergens: list[str] | None = None,
    budget: int | None = None,
    city: str = "Bengaluru",
    locality: str | None = None,
    is_eval_user: bool = False,
) -> User:
    email = email.strip().lower()
    if db.scalar(select(User).where(User.email == email)):
        raise Conflict("EMAIL_TAKEN", "An account with this email already exists.")
    loc = find_locality(city, locality)
    user = User(
        email=email,
        # Eval users never log in with a password; give them an unusable random one.
        password_hash=hash_password(password or secrets.token_urlsafe(32)),
        name=name,
        diet=diet,
        allergens=allergens or [],
        default_budget=budget,
        city=city,
        locality=loc.name,
        address_line=f"{loc.name}, {city}" if loc.name != CITY_CENTRE else f"City Centre, {city}",
        lat=loc.lat,
        lng=loc.lng,
        is_eval_user=is_eval_user,
    )
    db.add(user)
    db.flush()
    return user


def authenticate(db: Session, email: str, password: str) -> User:
    user = db.scalar(select(User).where(User.email == email.strip().lower()))
    if user is None or user.is_eval_user or not verify_password(password, user.password_hash):
        raise DomainError("INVALID_CREDENTIALS", "Wrong email or password.", http_status=401)
    return user


def issue_api_token(db: Session, user: User, label: str = "") -> tuple[str, ApiToken]:
    raw = new_api_token()
    row = ApiToken(user_id=user.id, token_hash=hash_api_token(raw), token_prefix=raw[:10], label=label)
    db.add(row)
    db.flush()
    return raw, row


def user_for_api_token(db: Session, raw: str) -> User | None:
    row = db.scalar(select(ApiToken).where(ApiToken.token_hash == hash_api_token(raw)))
    if row is None or row.revoked_at is not None:
        return None
    now = utcnow()
    last = as_utc(row.last_used_at)
    if last is None or (now - last).total_seconds() > 60:  # avoid a write on every call
        row.last_used_at = now
        db.commit()
    return db.get(User, row.user_id)


def list_api_tokens(db: Session, user: User) -> list[dict[str, Any]]:
    rows = db.scalars(
        select(ApiToken).where(ApiToken.user_id == user.id).order_by(ApiToken.created_at.desc())
    )
    return [
        {
            "id": r.id,
            "label": r.label,
            "prefix": r.token_prefix,
            "created_at": as_utc(r.created_at).isoformat(),
            "last_used_at": as_utc(r.last_used_at).isoformat() if r.last_used_at else None,
            "revoked": r.revoked_at is not None,
        }
        for r in rows
    ]


def revoke_api_token(db: Session, user: User, token_id: str) -> None:
    row = db.scalar(select(ApiToken).where(ApiToken.id == token_id, ApiToken.user_id == user.id))
    if row is None:
        raise NotFound("TOKEN_NOT_FOUND", "No such token.")
    row.revoked_at = row.revoked_at or utcnow()
    db.commit()


def eval_email() -> str:
    return f"eval+{uuid.uuid4().hex[:12]}@eval.twiggy.local"
