"""Health, reference data and the eval-token contract."""

from fastapi import APIRouter, Depends, Request
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.auth import service
from app.config import get_settings
from app.db import get_db
from app.domain.guardrails import ALLERGENS, DIETS
from app.domain.localities import LOCALITIES
from app.domain.views import profile_view
from app.limiter import limiter
from app.models import Restaurant
from app.schemas import EvalTokenIn

router = APIRouter(tags=["meta"])


@router.get("/healthz")
def healthz(db: Session = Depends(get_db)):
    db.execute(text("SELECT 1"))
    restaurants = db.scalar(select(func.count()).select_from(Restaurant))
    return {"status": "ok", "restaurants": restaurants}


@router.get("/api/meta")
def meta():
    return {
        "cities": {city: [loc.name for loc in locs] for city, locs in LOCALITIES.items()},
        "diets": list(DIETS),
        "allergens": list(ALLERGENS),
        "high_value_threshold": get_settings().high_value_threshold,
    }


@router.post("/api/eval/token")
@limiter.limit(lambda: get_settings().eval_token_rate_limit)
def eval_token(request: Request, body: EvalTokenIn | None = None, db: Session = Depends(get_db)):
    """Create a fresh, isolated test user with the given profile and return an MCP bearer token.

    Body (all optional): {"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500}
    """
    body = body or EvalTokenIn()
    user = service.create_user(
        db,
        email=service.eval_email(),
        password=None,
        name=body.name or "Eval User",
        diet=body.diet or "nonveg",
        allergens=body.allergens or [],
        budget=body.budget,
        city=body.city or "Bengaluru",
        locality=body.locality,
        is_eval_user=True,
    )
    raw, _ = service.issue_api_token(db, user, label="eval")
    db.commit()
    base = get_settings().public_base_url.rstrip("/")
    return {"token": raw, "user_id": user.id, "profile": profile_view(user), "mcp_url": f"{base}/mcp"}
