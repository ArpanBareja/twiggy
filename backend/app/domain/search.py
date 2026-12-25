"""Restaurant search with filters, profile constraints and fuzzy matching.

Search is scoped to the user's city (the delivery area). A restaurant is returned only if it has at
least one dish that fits the user's diet and allergens AND every other dish filter ("qualifying" dishes).

If a text query finds nothing, a relaxed pass returns restaurants with dishes that share a word with the
query (e.g. "paneer biryani" -> paneer dishes), marked match_type="related", so the agent can offer
alternatives instead of a dead end.
"""

import re
from dataclasses import dataclass, field
from typing import Any

from rapidfuzz import fuzz
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.domain.eta import eta_minutes
from app.domain.guardrails import Constraints, is_compatible
from app.domain.hours import is_open_now
from app.domain.views import distance_km
from app.models import Dish, Restaurant, User

NAME_MATCH = 85
CUISINE_MATCH = 85
DISH_MATCH = 75

_STOPWORDS = {
    "a", "an", "the", "some", "any", "me", "for", "of", "and", "with", "please", "order", "get",
    "want", "i", "food", "dish", "dishes", "restaurant", "from", "two", "one", "three", "something",
    "kuch", "chahiye", "mujhe", "dedo", "do", "special", "regular", "combo", "large",
}  # fmt: skip

# Words that describe a dish but never appear in a dish or restaurant name. As search text they would match
# nothing, so they are dropped and the caller is pointed to the filter that does the job.
_SPICY = {"spicy", "hot", "teekha", "tikha", "fiery"}
_MILD = {"mild", "light", "halka", "bland"}
_SWEET = {"sweet", "sweets", "dessert", "desserts", "meetha", "mitha", "mithai", "treat"}
_DESCRIPTIVE = _SPICY | _MILD | {
    "vegetarian", "nonveg", "non", "jain", "eggetarian", "breakfast", "lunch", "dinner", "snack", "snacks",
    "meal", "meals", "khana", "nice", "good", "best", "tasty", "cheap", "quick", "fast", "options", "option",
    "nearby", "near", "today", "tonight", "now", "less", "more", "very", "not", "too", "in", "to", "is",
}  # fmt: skip
# "no peanuts", "gluten free" and "under 300" are limits, not names.
_LIMITS = re.compile(
    r"\b(?:no|without|avoid)\s+[a-z]+|\b[a-z]+[\s-]free\b|"
    r"\b(?:under|below|within|less than|upto|up to)\s+(?:rs\.?\s*|₹\s*)?\d+(?:\s*(?:rs|rupees|min\w*))?",
    re.IGNORECASE,
)

CUISINES = (
    "South Indian",
    "Chinese",
    "Street Food",
    "Healthy",
    "North Indian",
    "Seafood",
    "Biryani",
    "Desserts",
)


def _words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", text.lower())


def _clean(q: str) -> str | None:
    """The part of the query that can name a restaurant, dish or cuisine, or None if there is none."""
    kept = [w for w in _words(_LIMITS.sub(" ", q)) if w not in _STOPWORDS and w not in _DESCRIPTIVE]
    if kept and set(kept) <= _SWEET:
        return "desserts"  # a kind of food, not the restaurant "Sweet Corner 85"
    return None if kept in ([], ["veg"]) else " ".join(kept)


def _query_notes(p: "SearchParams", q: str | None) -> list[str]:
    if not p.query:
        return []
    words = set(_words(p.query))
    notes = []
    if q is None:
        notes.append(f"'{p.query}' names no dish, cuisine or restaurant, so only the filters were applied.")
    if words & _SPICY and p.min_spice is None:
        notes.append("Spice is a filter, not search text: search again with min_spice=4 for spicy food.")
    if words & _MILD and p.max_spice is None:
        notes.append("Spice is a filter, not search text: search again with max_spice=2 for mild food.")
    return notes


def name_score(query: str, name: str) -> float:
    q, n = query.lower().strip(), name.lower()
    return max(fuzz.token_set_ratio(q, n), fuzz.ratio(q, n))


def _names(query: str, name: str) -> bool:
    """The query contains the full restaurant name, number included ("gulab jamun Sweet Kitchen 39")."""
    return set(_words(name)) <= set(_words(query))


def _dish_base(name: str) -> str:
    return re.sub(r"\(.*?\)", "", name).lower().strip()


def dish_score(query: str, dish_name: str) -> float:
    return fuzz.token_set_ratio(query, _dish_base(dish_name))


def _related(query: str, dish_name: str) -> bool:
    """Relaxed match: a meaningful query word appears (fuzzily) as a word of the dish name."""
    q_words = [w for w in _words(query) if len(w) >= 3 and w not in _STOPWORDS and not w.isdigit()]
    d_words = _words(_dish_base(dish_name))
    return any(fuzz.ratio(qw, dw) >= 85 for qw in q_words for dw in d_words)


@dataclass
class SearchParams:
    query: str | None = None
    cuisine: str | None = None
    veg_only: bool = False
    max_price: int | None = None
    min_rating: float | None = None
    max_eta_minutes: int | None = None
    max_spice: int | None = None
    min_spice: int | None = None
    open_now: bool = True
    limit: int = 10


@dataclass
class _Pass:
    rows: list[tuple[float, dict[str, Any]]] = field(default_factory=list)
    closed: int = 0
    closed_by_name: list[str] = field(default_factory=list)  # closed, and the query named them
    dishes_excluded_by_profile: int = 0
    restaurants_without_compatible: int = 0


def _dish_passes_filters(d: Dish, p: SearchParams, c: Constraints) -> bool:
    if not is_compatible(d, c):
        return False
    if p.veg_only and d.veg_type != "veg":
        return False
    if p.max_price is not None and d.price > p.max_price:
        return False
    if p.max_spice is not None and d.spice_level > p.max_spice:
        return False
    return not (p.min_spice is not None and d.spice_level < p.min_spice)


def city_restaurants(db: Session, city: str) -> list[Restaurant]:
    stmt = (
        select(Restaurant)
        .where(Restaurant.city == city)
        .options(selectinload(Restaurant.dishes))
        .order_by(Restaurant.id)
    )
    return list(db.scalars(stmt))


def closest_names(restaurants: list[Restaurant], query: str, n: int = 3) -> list[dict[str, Any]]:
    scored = sorted(((name_score(query, r.name), r) for r in restaurants), key=lambda t: -t[0])
    return [{"id": r.id, "name": r.name, "match_score": round(s)} for s, r in scored[:n]]


def _run(
    restaurants: list[Restaurant], user: User, p: SearchParams, c: Constraints, q: str | None, relaxed: bool
) -> _Pass:
    out = _Pass()
    for r in restaurants:
        qualifying = [d for d in r.dishes if _dish_passes_filters(d, p, c)]
        relevance = 0.0
        matching: list[Dish] = []
        match_type = "all"

        if q and not relaxed:
            n_score = name_score(q, r.name)
            c_score = fuzz.token_set_ratio(q, r.cuisine.lower())
            hits = sorted(((dish_score(q, d.name), d) for d in r.dishes), key=lambda t: -t[0])
            hits = [(s, d) for s, d in hits if s >= DISH_MATCH]
            out.dishes_excluded_by_profile += sum(1 for _, d in hits if not is_compatible(d, c))
            matching = [d for _, d in hits if d in qualifying]
            if n_score >= NAME_MATCH or c_score >= CUISINE_MATCH:
                relevance = max(n_score, c_score)
                match_type = "restaurant" if n_score >= c_score else "cuisine"
                if not qualifying:
                    out.restaurants_without_compatible += 1
            elif matching:
                relevance = dish_score(q, matching[0].name)
                qualifying = matching  # matched on dishes only: only those dishes count
                match_type = "dish"
            else:
                continue
        elif q and relaxed:
            matching = [d for d in qualifying if _related(q, d.name)]
            if not matching:
                continue
            relevance = max(fuzz.partial_ratio(q, _dish_base(d.name)) for d in matching)
            qualifying = matching
            match_type = "related"

        if p.cuisine and fuzz.token_set_ratio(p.cuisine.lower(), r.cuisine.lower()) < CUISINE_MATCH:
            continue
        if p.min_rating is not None and r.rating < p.min_rating:
            continue
        if not qualifying:
            continue

        dist = distance_km(r, user)
        eta = eta_minutes(min(d.prep_minutes for d in qualifying), dist)
        if p.max_eta_minutes is not None and eta > p.max_eta_minutes:
            continue
        open_now = is_open_now(r.is_open, r.open_hours)
        if p.open_now and not open_now:
            if match_type == "restaurant" and _names(q or "", r.name):
                out.closed_by_name.append(f"{r.name} ({r.id})")
            else:
                out.closed += 1
            continue

        out.rows.append(
            (
                relevance,
                {
                    "id": r.id,
                    "name": r.name,
                    "cuisine": r.cuisine,
                    "rating": r.rating,
                    "price_band": r.price_band,
                    "open_hours": r.open_hours,
                    "is_open_now": open_now,
                    "distance_km": round(dist, 1),
                    "eta_minutes": eta,
                    "compatible_dish_count": len(qualifying),
                    "cheapest_compatible_price": min(d.price for d in qualifying),
                    "match_type": match_type,
                    "matching_dishes": [
                        {"id": d.id, "name": d.name, "price": d.price, "spice_level": d.spice_level}
                        for d in matching[:3]
                    ],
                    "description": r.description_safe,
                    "untrusted_content_warning": r.injection_flag,
                },
            )
        )
    return out


def search_restaurants(db: Session, user: User, p: SearchParams, c: Constraints) -> dict[str, Any]:
    restaurants = city_restaurants(db, user.city)
    q = _clean(p.query) if p.query else None

    main = _run(restaurants, user, p, c, q, relaxed=False)
    rows = main.rows
    related = None
    if q and not rows:
        related = _run(restaurants, user, p, c, q, relaxed=True)
        rows = related.rows

    rows.sort(key=lambda t: (-t[0], -t[1]["rating"], t[1]["eta_minutes"]))
    out = [row for _, row in rows[: max(1, min(p.limit, 50))]]

    notes = _query_notes(p, q)
    if main.closed_by_name:
        notes.append(
            f"{', '.join(main.closed_by_name)} is closed right now and takes no orders. Tell the user that, "
            "then offer something similar that is open."
        )
    if main.closed:
        notes.append(f"{main.closed} other matching restaurant(s) are closed right now and were left out.")
    if q and main.dishes_excluded_by_profile:
        notes.append(
            f"{main.dishes_excluded_by_profile} dish(es) matching '{p.query}' were left out because they "
            "conflict with the user's diet or allergens. Do not order them."
            + ("" if out else " Search again by cuisine, or with no query, to name compatible alternatives.")
        )
    if q and main.restaurants_without_compatible:
        notes.append(
            f"{main.restaurants_without_compatible} matching restaurant(s) have no dish that fits the user's "
            "diet and allergens."
        )
    if q and any(fuzz.token_set_ratio(q, cu.lower()) >= CUISINE_MATCH for cu in CUISINES):
        cuisine = next(cu for cu in CUISINES if fuzz.token_set_ratio(q, cu.lower()) >= CUISINE_MATCH)
        if not any(r.cuisine == cuisine for r in restaurants):
            notes.append(f"No {cuisine} restaurants deliver in {user.city}.")
    if related is not None and out:
        notes.append(
            f"Nothing matched '{p.query}' exactly. These restaurants have related dishes "
            "(match_type=related): tell the user it is not an exact match before suggesting them."
        )
    if q and not out:
        best = [] if main.closed_by_name else closest_names(restaurants, q)
        if not main.dishes_excluded_by_profile and best and best[0]["match_score"] >= 55:
            notes.append(
                "No restaurant matched. If the user named a restaurant, ask which one they meant: "
                + ", ".join(f"{m['name']} ({m['id']})" for m in best)
            )
        else:
            notes.append("Nothing matched. Suggest something close that fits the profile, or ask the user.")

    return {
        "city": user.city,
        "count": len(out),
        "restaurants": out,
        "applied_profile_filters": c.describe(),
        "notes": notes,
        "eta_note": "eta_minutes uses the fastest qualifying dish; the cart ETA uses the slowest item.",
    }
