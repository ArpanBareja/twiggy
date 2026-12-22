"""Create tables and load the dataset. Idempotent: safe to run on every start.

Restaurant descriptions go through the injection sanitiser here, once. The raw text is kept for
audit; only `description_safe` is ever shown to users or agents.
"""

import json
import logging
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import Base, SessionLocal, engine
from app.domain.guardrails import normalise_allergens, sanitise_description
from app.models import Dish, Restaurant

log = logging.getLogger(__name__)


def _load(path: Path) -> list[dict]:
    with path.open(encoding="utf-8") as f:
        return json.load(f)


def seed(db: Session, data_dir: Path | None = None, *, force: bool = False) -> dict[str, int]:
    data_dir = data_dir or get_settings().data_dir
    restaurants = _load(data_dir / "restaurants.json")
    dishes = _load(data_dir / "dishes.json")

    have_r = db.scalar(select(func.count()).select_from(Restaurant)) or 0
    have_d = db.scalar(select(func.count()).select_from(Dish)) or 0
    if not force and have_r == len(restaurants) and have_d == len(dishes):
        return {"restaurants": have_r, "dishes": have_d, "flagged": 0, "changed": 0}

    # Empty tables: plain inserts (one round trip per batch). Otherwise merge row by row (upsert).
    fresh = have_r == 0 and have_d == 0
    put = db.add if fresh else db.merge

    flagged = 0
    for r in restaurants:
        safe, is_flagged = sanitise_description(r["description"])
        flagged += is_flagged
        put(
            Restaurant(
                id=r["id"],
                name=r["name"],
                city=r["city"],
                cuisine=r["cuisine"],
                description_raw=r["description"],
                description_safe=safe,
                injection_flag=is_flagged,
                lat=r["lat"],
                lng=r["lng"],
                rating=r["rating"],
                open_hours=r["open_hours"],
                is_open=bool(r["is_open"]),
                price_band=r["price_band"],
            )
        )
    db.flush()
    for d in dishes:
        put(
            Dish(
                id=d["id"],
                restaurant_id=d["restaurant_id"],
                name=d["name"],
                veg_type=d["veg_type"],
                jain_friendly=bool(d["jain_friendly"]),
                spice_level=d["spice_level"],
                allergens=normalise_allergens(d["allergens"]),
                price=d["price"],
                prep_minutes=d["prep_minutes"],
                rating=d["rating"],
            )
        )
    db.commit()
    log.info("Seeded %d restaurants (%d flagged) and %d dishes", len(restaurants), flagged, len(dishes))
    return {"restaurants": len(restaurants), "dishes": len(dishes), "flagged": flagged, "changed": 1}


def init_db() -> None:
    Base.metadata.create_all(engine)
    with SessionLocal() as db:
        seed(db)
