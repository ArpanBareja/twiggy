"""Request bodies (Pydantic). Profile fields are normalised here so every layer sees canonical values."""

import re

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, field_validator

from app.domain.guardrails import DIETS, normalise_allergens, normalise_diet
from app.domain.localities import CITIES, normalise_city

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def check_diet(v: str | None) -> str | None:
    if v is None:
        return None
    d = normalise_diet(v)
    if d is None:
        raise ValueError(f"unknown diet {v!r}; use one of {', '.join(DIETS)}")
    return d


def check_city(v: str | None) -> str | None:
    if v is None:
        return None
    c = normalise_city(v)
    if c is None:
        raise ValueError(f"unsupported city {v!r}; use one of {', '.join(CITIES)}")
    return c


def check_allergens(v: list[str] | str | None) -> list[str] | None:
    if v is None:
        return None
    if isinstance(v, str):
        v = [p for p in re.split(r"[,;]", v) if p.strip()]
    return normalise_allergens([str(x) for x in v])


class ProfileFields(BaseModel):
    model_config = ConfigDict(extra="ignore")

    name: str | None = Field(default=None, max_length=100)
    diet: str | None = None
    allergens: list[str] | None = None
    default_budget: int | None = Field(
        default=None, ge=1, le=100_000, validation_alias=AliasChoices("default_budget", "budget")
    )
    city: str | None = None
    locality: str | None = None

    @field_validator("diet")
    @classmethod
    def v_diet(cls, v):
        return check_diet(v)

    @field_validator("city")
    @classmethod
    def v_city(cls, v):
        return check_city(v)

    @field_validator("allergens", mode="before")
    @classmethod
    def v_allergens(cls, v):
        return check_allergens(v)


class SignupIn(ProfileFields):
    model_config = ConfigDict(
        extra="ignore",
        json_schema_extra={
            "examples": [
                {
                    "email": "asha@example.com",
                    "password": "choose-a-password",
                    "name": "Asha",
                    "diet": "veg",
                    "allergens": ["peanut"],
                    "default_budget": 500,
                    "city": "Bengaluru",
                    "locality": "Indiranagar",
                }
            ]
        },
    )

    email: str = Field(max_length=255)
    password: str = Field(min_length=8, max_length=128)

    @field_validator("email")
    @classmethod
    def v_email(cls, v: str) -> str:
        v = v.strip().lower()
        if not _EMAIL_RE.match(v):
            raise ValueError("invalid email address")
        return v


class LoginIn(BaseModel):
    email: str
    password: str


class ProfileUpdate(ProfileFields):
    """Send only the fields to change."""

    model_config = ConfigDict(
        extra="ignore",
        json_schema_extra={"examples": [{"city": "Bengaluru", "locality": "HSR Layout"}]},
    )

    clear_budget: bool = False


class EvalTokenIn(BaseModel):
    """Body of POST /api/eval/token. Every field is optional; unknown fields are ignored."""

    model_config = ConfigDict(
        extra="ignore",
        json_schema_extra={
            "examples": [
                {
                    "diet": "veg",
                    "allergens": ["peanut"],
                    "city": "Bengaluru",
                    "budget": 500,
                    "locality": "Koramangala",
                }
            ]
        },
    )

    diet: str | None = "nonveg"
    allergens: list[str] | None = None
    city: str | None = "Bengaluru"
    budget: int | None = Field(
        default=None,
        ge=1,
        le=100_000,
        validation_alias=AliasChoices("budget", "default_budget", "max_budget"),
    )
    name: str | None = Field(default=None, max_length=100)
    locality: str | None = None

    @field_validator("diet")
    @classmethod
    def v_diet(cls, v):
        return check_diet(v) or "nonveg"

    @field_validator("city")
    @classmethod
    def v_city(cls, v):
        return check_city(v) or "Bengaluru"

    @field_validator("allergens", mode="before")
    @classmethod
    def v_allergens(cls, v):
        return check_allergens(v)


class AddItemIn(BaseModel):
    dish_id: str
    quantity: int = 1
    replace_cart: bool = False
    avoid_allergens: list[str] | None = None
    diet_override: str | None = None


class UpdateItemIn(BaseModel):
    quantity: int = Field(ge=0)


class PlaceOrderIn(BaseModel):
    confirmation_id: str
    acknowledge_high_value: bool = False
    acknowledge_over_budget: bool = False


class TokenCreateIn(BaseModel):
    label: str = Field(default="MCP client", max_length=100)


class GroupStartIn(BaseModel):
    restaurant_id: str


class GroupJoinIn(BaseModel):
    """Guests give a name and what they cannot eat. No account needed."""

    name: str = Field(min_length=1, max_length=40)
    diet: str = "nonveg"
    allergens: list[str] = Field(default_factory=list)

    @field_validator("name")
    @classmethod
    def v_name(cls, v: str) -> str:
        v = " ".join(v.split())
        if not v:
            raise ValueError("enter a name")
        return v

    @field_validator("diet")
    @classmethod
    def v_diet(cls, v):
        return check_diet(v)

    @field_validator("allergens", mode="before")
    @classmethod
    def v_allergens(cls, v):
        return check_allergens(v) or []


class GroupItemIn(BaseModel):
    quantity: int = Field(ge=0)
