"""FastAPI dependencies: resolve the current user from a Bearer token.

Accepts either a login JWT (web app) or an MCP API token (tg_...), so the eval runner and
MCP clients can also read cart and order state over REST.
"""

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.auth.security import API_TOKEN_PREFIX, decode_jwt
from app.auth.service import user_for_api_token
from app.db import SessionLocal, get_db
from app.domain.errors import DomainError
from app.models import User


class Unauthorized(DomainError):
    http_status = 401


def bearer_token(request: Request) -> str | None:
    header = request.headers.get("authorization", "")
    scheme, _, token = header.partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        return None
    return token.strip()


def resolve_user(db: Session, token: str | None) -> User | None:
    if not token:
        return None
    if token.startswith(API_TOKEN_PREFIX):
        return user_for_api_token(db, token)
    user_id = decode_jwt(token)
    return db.get(User, user_id) if user_id else None


# Declares the Bearer scheme in OpenAPI so /docs shows an "Authorize" button.
bearer_scheme = HTTPBearer(auto_error=False, description="Login JWT or MCP token (tg_...)")


def current_user(
    request: Request,
    _creds: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    db: Session = Depends(get_db),
) -> User:
    user = resolve_user(db, bearer_token(request))
    if user is None:
        raise Unauthorized("UNAUTHORIZED", "Missing or invalid bearer token.")
    return user


def current_user_id(
    request: Request, _creds: HTTPAuthorizationCredentials | None = Depends(bearer_scheme)
) -> str:
    """Like current_user, but holds no database connection afterwards. For long streams."""
    with SessionLocal() as db:
        user = resolve_user(db, bearer_token(request))
        if user is None:
            raise Unauthorized("UNAUTHORIZED", "Missing or invalid bearer token.")
        return user.id


def optional_user(
    request: Request,
    _creds: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    db: Session = Depends(get_db),
) -> User | None:
    return resolve_user(db, bearer_token(request))
