"""Group orders: friends add their own dishes to one shared cart, the host confirms and pays.

* Every dish is checked against the diet and allergens of the person who eats it, when it is added and again
  at preview and place time. The host's own profile applies to the host's dishes only.
* A guest proves who they are with a random token and can change only their own items.
* Guests see names and dishes. They never see the host's address or anyone else's diet or allergens.
* Ordering uses the same confirmation as a normal cart (see confirmation.py).
"""

import secrets
from datetime import timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.auth.security import hash_api_token
from app.config import get_settings
from app.db import as_utc, utcnow
from app.domain import catalog
from app.domain.cart import user_constraints
from app.domain.errors import Conflict, DomainError, Forbidden, NotFound
from app.domain.guardrails import Constraints, check_dish
from app.domain.orders import compute_status
from app.domain.views import restaurant_brief
from app.live import notify
from app.models import GroupCart, GroupItem, GroupMember, User

LIFETIME = timedelta(hours=3)
MAX_MEMBERS = 20


def topic(code: str) -> str:
    return f"group:{code}"


def _is_live(g: GroupCart) -> bool:
    return g.status == "OPEN" and as_utc(g.expires_at) > utcnow()


def _load(db: Session, code: str, *, lock: bool = False) -> GroupCart:
    stmt = (
        select(GroupCart)
        .where(GroupCart.code == code)
        .options(
            selectinload(GroupCart.host),
            selectinload(GroupCart.restaurant),
            selectinload(GroupCart.order),
            selectinload(GroupCart.members).selectinload(GroupMember.items).selectinload(GroupItem.dish),
        )
    )
    # Locked while items change or the order is placed, so nothing slips in between check and order.
    group = db.scalar(stmt.with_for_update(of=GroupCart) if lock else stmt)
    if group is None:
        raise NotFound("GROUP_NOT_FOUND", "This group order does not exist. Check the link.")
    return group


def _ensure_live(g: GroupCart) -> None:
    if not _is_live(g):
        why = {"ORDERED": "has already been ordered", "CANCELLED": "was cancelled by the host"}
        raise Conflict("GROUP_CLOSED", f"This group order {why.get(g.status, 'has expired')}.")


def _constraints(g: GroupCart, m: GroupMember) -> Constraints:
    if m.is_host:
        return user_constraints(g.host)  # always the current profile
    return Constraints.build(m.diet, list(m.allergens or []))


def group_view(g: GroupCart, me: GroupMember | None = None) -> dict[str, Any]:
    items = [
        {
            "member_id": m.id,
            "dish_id": i.dish_id,
            "name": i.dish.name,
            "price": i.dish.price,
            "quantity": i.quantity,
            "line_total": i.dish.price * i.quantity,
        }
        for m in g.members
        for i in m.items
    ]
    status = g.status if g.status != "OPEN" or _is_live(g) else "EXPIRED"
    order = None
    if g.order is not None:
        st = compute_status(g.order)
        order = {"status": st["status"], "eta_remaining_minutes": st["eta_remaining_minutes"]}
    return {
        "code": g.code,
        "status": status,
        "host_name": next((m.name for m in g.members if m.is_host), "The host"),
        "restaurant": restaurant_brief(g.restaurant),
        "members": [{"id": m.id, "name": m.name, "is_host": m.is_host} for m in g.members],
        "items": items,
        "total": sum(i["line_total"] for i in items),
        "expires_at": as_utc(g.expires_at).isoformat(),
        "order": order,
        "me": me.id if me else None,
    }


def start_group(db: Session, host: User, restaurant_id: str) -> dict[str, Any]:
    if (current := _current(db, host)) is not None:
        raise Conflict(
            "GROUP_ALREADY_OPEN",
            "You already have a group order open. Finish or cancel it first.",
            details={"code": current.code},
        )
    restaurant = catalog.get_restaurant(db, restaurant_id)
    catalog.ensure_deliverable(restaurant, host)
    catalog.ensure_open(restaurant)
    me = GroupMember(name=(host.name.split() or ["Host"])[0][:40], is_host=True)
    group = GroupCart(
        code=secrets.token_urlsafe(9),
        host_user_id=host.id,
        restaurant_id=restaurant.id,
        expires_at=utcnow() + LIFETIME,
        members=[me],
    )
    db.add(group)
    db.commit()
    return group_view(_load(db, group.code), me)


def _current(db: Session, host: User) -> GroupCart | None:
    return db.scalar(
        select(GroupCart)
        .where(GroupCart.host_user_id == host.id, GroupCart.status == "OPEN", GroupCart.expires_at > utcnow())
        .order_by(GroupCart.created_at.desc())
        .limit(1)
    )


def current_group(db: Session, host: User) -> dict[str, Any] | None:
    group = _current(db, host)
    if group is None:
        return None
    group = _load(db, group.code)
    return group_view(group, next(m for m in group.members if m.is_host))


def cancel_group(db: Session, host: User, code: str) -> None:
    group = host_group(db, host, code, lock=True)
    _ensure_live(group)
    group.status = "CANCELLED"
    db.commit()
    notify(topic(code))


def host_group(db: Session, host: User, code: str, *, lock: bool = False) -> GroupCart:
    group = _load(db, code, lock=lock)
    if group.host_user_id != host.id:
        raise Forbidden("NOT_THE_HOST", "Only the person who started this group order can do that.")
    return group


def join_group(
    db: Session, code: str, *, name: str, diet: str, allergens: list[str]
) -> tuple[str, dict[str, Any]]:
    group = _load(db, code, lock=True)
    _ensure_live(group)
    if len(group.members) >= MAX_MEMBERS:
        raise Conflict("GROUP_FULL", f"This group order is full ({MAX_MEMBERS} people).")
    taken = {m.name.casefold() for m in group.members}
    if name.casefold() in taken:
        raise Conflict("NAME_TAKEN", f"Someone called {name} is already in this group. Use another name.")
    token = "grp_" + secrets.token_urlsafe(24)
    me = GroupMember(name=name, diet=diet, allergens=allergens, token_hash=hash_api_token(token))
    group.members.append(me)
    db.commit()
    notify(topic(code))
    return token, group_view(group, me)


def find_member(g: GroupCart, *, token: str | None, user: User | None) -> GroupMember | None:
    """The person making the request: a guest by token, or the host by login."""
    if token:
        hashed = hash_api_token(token)
        return next((m for m in g.members if m.token_hash == hashed), None)
    if user is not None and user.id == g.host_user_id:
        return next(m for m in g.members if m.is_host)
    return None


def _require_member(g: GroupCart, token: str | None, user: User | None) -> GroupMember:
    member = find_member(g, token=token, user=user)
    if member is None:
        raise DomainError("JOIN_FIRST", "Join this group order first.", http_status=401)
    return member


def view_group(db: Session, code: str, *, token: str | None = None, user: User | None = None):
    group = _load(db, code)
    return group_view(group, find_member(group, token=token, user=user))


def member_menu(db: Session, code: str, *, token: str | None, user: User | None) -> dict[str, Any]:
    group = _load(db, code)
    member = _require_member(group, token, user)
    menu = catalog.get_menu(db, group.host, group.restaurant_id, _constraints(group, member))
    # distance_km would let a guest work out where the host lives.
    keep = ("id", "name", "price", "veg_type", "jain_friendly", "spice_level", "allergens", "rating")
    return {
        "restaurant": restaurant_brief(group.restaurant),
        "dishes": [{k: d[k] for k in keep} for d in menu["dishes"]],
        "applied_filters": menu["applied_profile_filters"],
        "notes": menu["notes"],
    }


def set_item(
    db: Session, code: str, dish_id: str, quantity: int, *, token: str | None, user: User | None
) -> dict[str, Any]:
    """Set how many of a dish this member wants. 0 removes it."""
    group = _load(db, code, lock=True)
    member = _require_member(group, token, user)
    _ensure_live(group)
    dish = catalog.get_dish(db, dish_id)
    existing = next((i for i in member.items if i.dish_id == dish.id), None)
    if quantity == 0:
        if existing:
            member.items.remove(existing)
    else:
        limit = get_settings().max_item_quantity
        if quantity < 0 or quantity > limit:
            raise DomainError("INVALID_QUANTITY", f"Quantity must be between 0 and {limit}.")
        if dish.restaurant_id != group.restaurant_id:
            raise Conflict(
                "CART_RESTAURANT_MISMATCH", f"This group orders from {group.restaurant.name} only."
            )
        catalog.ensure_open(group.restaurant)
        c = _constraints(group, member)
        if violations := check_dish(dish, c):
            v = next((x for x in violations if x.code == "ALLERGEN_CONFLICT"), violations[0])
            restaurant = catalog.get_restaurant(db, group.restaurant_id)
            raise DomainError(
                v.code,
                " ".join(x.message for x in violations) + " It was not added.",
                alternatives=catalog.safe_alternatives(restaurant, dish, c),
                details={"dish_id": dish.id},
            )
        if existing:
            existing.quantity = quantity
        else:
            member.items.append(GroupItem(dish_id=dish.id, dish=dish, quantity=quantity))
    db.commit()
    notify(topic(code))
    return group_view(group, member)


def recheck(group: GroupCart) -> None:
    """Every rule again, per person, before a preview and before the order."""
    _ensure_live(group)
    if not any(m.items for m in group.members):
        raise DomainError("CART_EMPTY", "Nobody has added a dish yet.")
    catalog.ensure_deliverable(group.restaurant, group.host)
    catalog.ensure_open(group.restaurant)
    for m in group.members:
        c = _constraints(group, m)
        for i in m.items:
            if v := check_dish(i.dish, c):
                raise DomainError(
                    v[0].code,
                    f"{m.name}'s dish cannot be ordered. {v[0].message}",
                    details={"dish_id": i.dish_id},
                )


def group_by_id(db: Session, group_id: str) -> GroupCart:
    code = db.scalar(select(GroupCart.code).where(GroupCart.id == group_id))
    return _load(db, code or "", lock=True)
