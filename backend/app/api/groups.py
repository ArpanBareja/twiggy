"""Group orders. The host signs in; guests use the token they got on joining (X-Group-Token header)."""

from fastapi import APIRouter, Depends, Header, Request
from sqlalchemy.orm import Session

from app import live
from app.auth.deps import current_user, optional_user
from app.db import SessionLocal, get_db
from app.domain import confirmation, groups
from app.limiter import limiter
from app.models import User
from app.schemas import GroupItemIn, GroupJoinIn, GroupStartIn

router = APIRouter(prefix="/api/groups", tags=["group orders"])

GuestToken = Header(default=None, alias="X-Group-Token")


@router.post("", status_code=201)
def start(body: GroupStartIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    return groups.start_group(db, user, body.restaurant_id)


@router.get("/current")
def current(user: User = Depends(current_user), db: Session = Depends(get_db)):
    """The group order the signed-in user is hosting, if one is open."""
    return {"group": groups.current_group(db, user)}


@router.get("/{code}")
@limiter.limit("120/minute")
def view(
    request: Request,
    code: str,
    token: str | None = GuestToken,
    user: User | None = Depends(optional_user),
    db: Session = Depends(get_db),
):
    return groups.view_group(db, code, token=token, user=user)


@router.delete("/{code}", status_code=204)
def cancel(code: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    groups.cancel_group(db, user, code)


@router.post("/{code}/join", status_code=201)
@limiter.limit("30/minute")
def join(request: Request, code: str, body: GroupJoinIn, db: Session = Depends(get_db)):
    token, group = groups.join_group(db, code, name=body.name, diet=body.diet, allergens=body.allergens)
    return {"token": token, "group": group}


@router.get("/{code}/menu")
def menu(
    code: str,
    token: str | None = GuestToken,
    user: User | None = Depends(optional_user),
    db: Session = Depends(get_db),
):
    """The restaurant's dishes that this person can eat."""
    return groups.member_menu(db, code, token=token, user=user)


@router.put("/{code}/items/{dish_id}")
def set_item(
    code: str,
    dish_id: str,
    body: GroupItemIn,
    token: str | None = GuestToken,
    user: User | None = Depends(optional_user),
    db: Session = Depends(get_db),
):
    return groups.set_item(db, code, dish_id, body.quantity, token=token, user=user)


@router.post("/{code}/preview")
def preview(code: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Freeze the group cart into a normal order preview. Confirm it with POST /api/orders."""
    return confirmation.preview_group_order(db, user, code)


@router.get("/{code}/events")
@limiter.limit("60/minute")
def follow_group(request: Request, code: str):
    """Live view: a `group` event now and at every change, until the order is delivered or the group ends."""

    def load():
        with SessionLocal() as db:
            group = groups.view_group(db, code)
        done = group["status"] in ("CANCELLED", "EXPIRED")
        done = done or bool(group["order"] and group["order"]["status"] in ("DELIVERED", "CANCELLED"))
        return group, done, None

    load()  # 404 before streaming
    return live.stream(live.follow("group", groups.topic(code), load))
