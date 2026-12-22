"""Restaurant and dish lookups, menus and safe alternatives."""

from typing import Any

from rapidfuzz import fuzz
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.domain.errors import DomainError, NotFound
from app.domain.eta import eta_minutes
from app.domain.guardrails import Constraints, is_compatible
from app.domain.hours import closed_reason, is_open_now
from app.domain.views import dish_brief, dish_view, distance_km, restaurant_info
from app.models import Dish, Restaurant, User


def get_restaurant(db: Session, restaurant_id: str) -> Restaurant:
    rid = restaurant_id.strip().upper()
    r = db.scalar(select(Restaurant).where(Restaurant.id == rid).options(selectinload(Restaurant.dishes)))
    if r is None:
        raise NotFound("RESTAURANT_NOT_FOUND", f"No restaurant with id {restaurant_id}.")
    return r


def get_dish(db: Session, dish_id: str) -> Dish:
    did = dish_id.strip().upper()
    d = db.get(Dish, did)
    if d is None:
        raise NotFound("DISH_NOT_FOUND", f"No dish with id {dish_id}.")
    return d


def ensure_deliverable(r: Restaurant, user: User) -> None:
    if r.city != user.city:
        raise DomainError(
            "NOT_DELIVERABLE",
            f"{r.name} is in {r.city}, but the delivery address is in {user.city}. "
            f"Only restaurants in {user.city} can deliver there.",
            details={"restaurant_city": r.city, "user_city": user.city},
        )


def ensure_open(r: Restaurant) -> None:
    if not is_open_now(r.is_open, r.open_hours):
        raise DomainError(
            "RESTAURANT_CLOSED",
            f"{r.name}: {closed_reason(r.is_open, r.open_hours)}",
            details={"restaurant_id": r.id, "open_hours": r.open_hours, "is_open_today": r.is_open},
        )


def safe_alternatives(r: Restaurant, like: Dish | None, c: Constraints, n: int = 3) -> list[dict[str, Any]]:
    """Up to n compatible dishes from the same restaurant, most similar to `like` first."""
    pool = [d for d in r.dishes if is_compatible(d, c) and (like is None or d.id != like.id)]

    def score(d: Dish) -> tuple[float, float]:
        if like is None:
            return (0.0, -d.rating)
        sim = fuzz.token_set_ratio(like.name.lower(), d.name.lower())
        spice_gap = abs(like.spice_level - d.spice_level) * 5
        return (-(sim - spice_gap), -d.rating)

    return [dish_brief(d) for d in sorted(pool, key=score)[:n]]


def get_menu(
    db: Session,
    user: User,
    restaurant_id: str,
    c: Constraints,
    *,
    only_compatible: bool = True,
    max_price: int | None = None,
    max_spice: int | None = None,
    min_spice: int | None = None,
) -> dict[str, Any]:
    r = get_restaurant(db, restaurant_id)
    dist = distance_km(r, user)
    dishes = []
    hidden = 0
    for d in r.dishes:
        if max_price is not None and d.price > max_price:
            continue
        if max_spice is not None and d.spice_level > max_spice:
            continue
        if min_spice is not None and d.spice_level < min_spice:
            continue
        view = dish_view(d, c)
        if only_compatible and not view["compatible"]:
            hidden += 1
            continue
        view["eta_minutes"] = eta_minutes(d.prep_minutes, dist)
        dishes.append(view)

    info = restaurant_info(r)
    info["distance_km"] = round(dist, 1)
    info["deliverable"] = r.city == user.city
    notes = []
    if hidden:
        notes.append(f"{hidden} dish(es) hidden because they conflict with the user's diet or allergens.")
    if not info["deliverable"]:
        notes.append(
            f"This restaurant is in {r.city}; the user's address is in {user.city}, so it cannot deliver."
        )
    if not info["is_open_now"]:
        notes.append(closed_reason(r.is_open, r.open_hours))
    return {
        "restaurant": info,
        "dishes": dishes,
        "applied_profile_filters": c.describe(),
        "notes": notes,
    }
