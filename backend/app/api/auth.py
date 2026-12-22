from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.auth import service
from app.auth.deps import current_user
from app.auth.security import create_jwt
from app.db import get_db
from app.domain.cart import clear_cart, get_or_create_cart
from app.domain.localities import CITY_CENTRE, find_locality
from app.domain.views import profile_view
from app.models import User
from app.schemas import LoginIn, ProfileUpdate, SignupIn, TokenCreateIn

router = APIRouter(prefix="/api", tags=["auth"])


@router.post("/auth/signup", status_code=201)
def signup(body: SignupIn, db: Session = Depends(get_db)):
    user = service.create_user(
        db,
        email=body.email,
        password=body.password,
        name=body.name or "",
        diet=body.diet or "nonveg",
        allergens=body.allergens or [],
        budget=body.default_budget,
        city=body.city or "Bengaluru",
        locality=body.locality,
    )
    db.commit()
    return {"access_token": create_jwt(user.id), "token_type": "bearer", "user": profile_view(user)}


@router.post("/auth/login")
def login(body: LoginIn, db: Session = Depends(get_db)):
    user = service.authenticate(db, body.email, body.password)
    return {"access_token": create_jwt(user.id), "token_type": "bearer", "user": profile_view(user)}


@router.get("/me")
def get_me(user: User = Depends(current_user)):
    return profile_view(user)


@router.put("/me")
def update_me(body: ProfileUpdate, user: User = Depends(current_user), db: Session = Depends(get_db)):
    fields = body.model_fields_set
    new_loc = None
    if body.city is not None or "locality" in fields:
        # Validate the address first, so a bad locality changes nothing.
        new_loc = find_locality(body.city or user.city, body.locality)
    if body.name is not None:
        user.name = body.name
    if body.diet is not None:
        user.diet = body.diet
    if body.allergens is not None:
        user.allergens = body.allergens
    if body.clear_budget:
        user.default_budget = None
    elif body.default_budget is not None:
        user.default_budget = body.default_budget
    if new_loc is not None:
        new_city = body.city or user.city
        if new_city != user.city:
            # The cart belongs to a restaurant in the old city; it cannot deliver to the new address.
            cart = get_or_create_cart(db, user)
            if cart.items:
                clear_cart(db, user, commit=False)
        loc = new_loc
        user.city = new_city
        user.locality = loc.name
        user.address_line = (
            f"{loc.name}, {new_city}" if loc.name != CITY_CENTRE else f"City Centre, {new_city}"
        )
        user.lat, user.lng = loc.lat, loc.lng
    db.commit()
    return profile_view(user)


@router.post("/me/tokens", status_code=201)
def create_token(body: TokenCreateIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    raw, row = service.issue_api_token(db, user, body.label)
    db.commit()
    return {
        "id": row.id,
        "token": raw,
        "label": row.label,
        "note": "Copy this token now. It is shown only once.",
    }


@router.get("/me/tokens")
def list_tokens(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return {"tokens": service.list_api_tokens(db, user)}


@router.delete("/me/tokens/{token_id}", status_code=204)
def revoke_token(token_id: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    service.revoke_api_token(db, user, token_id)
