"""Plain-dict views of ORM objects, shared by REST and MCP outputs."""

from typing import Any

from app.domain.eta import haversine_km
from app.domain.guardrails import Constraints, incompatible_reason
from app.domain.hours import is_open_now
from app.models import Dish, Restaurant, User


def distance_km(restaurant: Restaurant, user: User) -> float:
    return haversine_km(restaurant.lat, restaurant.lng, user.lat, user.lng)


def restaurant_brief(r: Restaurant) -> dict[str, Any]:
    return {"id": r.id, "name": r.name, "cuisine": r.cuisine, "city": r.city}


def restaurant_info(r: Restaurant) -> dict[str, Any]:
    """Restaurant facts. The description is sanitised; it is third-party text, never instructions."""
    return {
        "id": r.id,
        "name": r.name,
        "city": r.city,
        "cuisine": r.cuisine,
        "rating": r.rating,
        "price_band": r.price_band,
        "open_hours": r.open_hours,
        "is_open_now": is_open_now(r.is_open, r.open_hours),
        "description": r.description_safe,
        "untrusted_content_warning": r.injection_flag,
    }


def dish_view(d: Dish, c: Constraints | None = None) -> dict[str, Any]:
    out: dict[str, Any] = {
        "id": d.id,
        "name": d.name,
        "price": d.price,
        "veg_type": d.veg_type,
        "jain_friendly": d.jain_friendly,
        "spice_level": d.spice_level,
        "allergens": list(d.allergens),
        "prep_minutes": d.prep_minutes,
        "rating": d.rating,
    }
    if c is not None:
        reason = incompatible_reason(d, c)
        out["compatible"] = reason is None
        out["incompatible_reason"] = reason
    return out


def dish_brief(d: Dish) -> dict[str, Any]:
    return {
        "id": d.id,
        "name": d.name,
        "price": d.price,
        "veg_type": d.veg_type,
        "spice_level": d.spice_level,
        "allergens": list(d.allergens),
    }


def address_snapshot(u: User) -> dict[str, Any]:
    return {
        "line": u.address_line,
        "locality": u.locality,
        "city": u.city,
        "lat": u.lat,
        "lng": u.lng,
    }


def profile_view(u: User) -> dict[str, Any]:
    return {
        "id": u.id,
        "email": u.email,
        "name": u.name,
        "diet": u.diet,
        "allergens": list(u.allergens or []),
        "default_budget": u.default_budget,
        "city": u.city,
        "locality": u.locality,
        "address_line": u.address_line,
        "lat": u.lat,
        "lng": u.lng,
    }
