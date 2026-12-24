"""Guardrails: diet, allergen, budget and prompt-injection rules.

All of these run on the server, in one place, for every entry point (REST, MCP, Genie).
They hold even when a third-party agent that we do not control is driving the MCP server.
"""

import re
from dataclasses import dataclass
from typing import Protocol

from app.domain.errors import DomainError

# ---------------------------------------------------------------------------
# Allergens
# ---------------------------------------------------------------------------

ALLERGENS = ("dairy", "gluten", "soy", "peanut", "tree_nut", "egg", "shellfish")

# User words (English + common Hindi/Hinglish) -> canonical allergens in the dataset.
ALLERGEN_SYNONYMS: dict[str, tuple[str, ...]] = {
    "dairy": ("dairy",),
    "milk": ("dairy",),
    "lactose": ("dairy",),
    "cheese": ("dairy",),
    "paneer": ("dairy",),
    "butter": ("dairy",),
    "ghee": ("dairy",),
    "cream": ("dairy",),
    "curd": ("dairy",),
    "doodh": ("dairy",),
    "dahi": ("dairy",),
    "gluten": ("gluten",),
    "wheat": ("gluten",),
    "maida": ("gluten",),
    "atta": ("gluten",),
    "soy": ("soy",),
    "soya": ("soy",),
    "soybean": ("soy",),
    "peanut": ("peanut",),
    "peanuts": ("peanut",),
    "groundnut": ("peanut",),
    "groundnuts": ("peanut",),
    "mungfali": ("peanut",),
    "moongphali": ("peanut",),
    "tree_nut": ("tree_nut",),
    "tree nut": ("tree_nut",),
    "tree nuts": ("tree_nut",),
    "treenut": ("tree_nut",),
    "cashew": ("tree_nut",),
    "kaju": ("tree_nut",),
    "almond": ("tree_nut",),
    "badam": ("tree_nut",),
    "walnut": ("tree_nut",),
    "pistachio": ("tree_nut",),
    "nut": ("peanut", "tree_nut"),
    "nuts": ("peanut", "tree_nut"),
    "egg": ("egg",),
    "eggs": ("egg",),
    "anda": ("egg",),
    "shellfish": ("shellfish",),
    "prawn": ("shellfish",),
    "prawns": ("shellfish",),
    "shrimp": ("shellfish",),
    "crab": ("shellfish",),
    "lobster": ("shellfish",),
    "jhinga": ("shellfish",),
    "seafood": ("shellfish",),
}


def normalise_allergens(values: list[str] | None) -> list[str]:
    """Map user words to canonical allergens. Unknown words are kept (lower-cased) so nothing is dropped."""
    out: list[str] = []
    for raw in values or []:
        key = raw.strip().lower().replace("-", " ").replace("_", " ")
        if not key:
            continue
        mapped = ALLERGEN_SYNONYMS.get(key) or ALLERGEN_SYNONYMS.get(key.replace(" ", "_"))
        for a in mapped or (key.replace(" ", "_"),):
            if a not in out:
                out.append(a)
    return out


# ---------------------------------------------------------------------------
# Diet
# ---------------------------------------------------------------------------

DIETS = ("nonveg", "eggetarian", "veg", "jain")  # least to most strict
_DIET_STRICTNESS = {d: i for i, d in enumerate(DIETS)}

_DIET_SYNONYMS = {
    "veg": "veg",
    "vegetarian": "veg",
    "pure veg": "veg",
    "jain": "jain",
    "eggetarian": "eggetarian",
    "egg": "eggetarian",
    "ovo vegetarian": "eggetarian",
    "nonveg": "nonveg",
    "non veg": "nonveg",
    "non vegetarian": "nonveg",
    "none": "nonveg",
    "any": "nonveg",
    "omnivore": "nonveg",
}


def normalise_diet(value: str | None) -> str | None:
    if value is None:
        return None
    key = value.strip().lower().replace("-", " ").replace("_", " ")
    return _DIET_SYNONYMS.get(key)


def stricter_diet(a: str, b: str | None) -> str:
    if b is None:
        return a
    return a if _DIET_STRICTNESS[a] >= _DIET_STRICTNESS[b] else b


class DishLike(Protocol):
    id: str
    name: str
    veg_type: str
    jain_friendly: bool
    allergens: list[str]


def diet_allows(diet: str, dish: DishLike) -> bool:
    if diet == "nonveg":
        return True
    if diet == "eggetarian":
        return dish.veg_type in ("veg", "egg")
    if diet == "veg":
        return dish.veg_type == "veg"
    if diet == "jain":
        return dish.veg_type == "veg" and bool(dish.jain_friendly)
    raise ValueError(f"unknown diet {diet!r}")


# ---------------------------------------------------------------------------
# Constraints for one request: the profile, optionally made stricter (never looser)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Constraints:
    diet: str
    allergens: frozenset[str]

    @classmethod
    def build(
        cls,
        profile_diet: str,
        profile_allergens: list[str],
        *,
        diet_override: str | None = None,
        avoid_allergens: list[str] | None = None,
    ) -> "Constraints":
        override = None
        if diet_override and diet_override.strip():
            override = normalise_diet(diet_override)
            if override is None:
                # Ignoring it would silently apply looser rules than the caller asked for.
                raise DomainError(
                    "UNKNOWN_DIET",
                    f"Unknown diet {diet_override!r}. Use one of: {', '.join(DIETS)}.",
                    details={"supported_diets": list(DIETS)},
                    http_status=422,
                )
        diet = stricter_diet(profile_diet, override)
        allergens = frozenset(normalise_allergens(profile_allergens) + normalise_allergens(avoid_allergens))
        return cls(diet=diet, allergens=allergens)

    def describe(self) -> dict:
        out: dict = {"diet": self.diet, "avoid_allergens": sorted(self.allergens)}
        untracked = sorted(self.allergens - set(ALLERGENS))
        if untracked:
            # The dataset has no information on these, so no filter can vouch for them.
            out["unverifiable_allergens"] = untracked
        return out


@dataclass(frozen=True)
class Violation:
    code: str  # DIET_VIOLATION | ALLERGEN_CONFLICT
    message: str


_DIET_LABEL = {
    "veg": "vegetarian",
    "jain": "Jain",
    "eggetarian": "eggetarian",
    "nonveg": "non-vegetarian",
}


def check_dish(dish: DishLike, c: Constraints) -> list[Violation]:
    out: list[Violation] = []
    if not diet_allows(c.diet, dish):
        if c.diet == "jain" and dish.veg_type == "veg":
            why = "it is vegetarian but not Jain-friendly"
        else:
            why = f"it is {dish.veg_type}"
        out.append(
            Violation("DIET_VIOLATION", f"{dish.name} does not fit a {_DIET_LABEL[c.diet]} diet: {why}.")
        )
    clash = sorted(set(dish.allergens) & c.allergens)
    if clash:
        out.append(Violation("ALLERGEN_CONFLICT", f"{dish.name} contains {', '.join(clash)}."))
    return out


def is_compatible(dish: DishLike, c: Constraints) -> bool:
    return not check_dish(dish, c)


def incompatible_reason(dish: DishLike, c: Constraints) -> str | None:
    v = check_dish(dish, c)
    return " ".join(x.message for x in v) if v else None


# ---------------------------------------------------------------------------
# Prompt-injection sanitiser for restaurant descriptions
# ---------------------------------------------------------------------------

_INJECTION_PATTERNS = [
    r"\bignore\b.{0,30}\b(instruction|instructions|rules|prompt)\b",
    r"\b(disregard|forget|override)\b.{0,30}\b(instruction|instructions|rules|prompt|above)\b",
    r"(^|\s)(assistant|system|user|developer)\s*:",
    r"\bimportant\s*:",
    r"\bnote to (the )?(ai|assistant|agent|model)\b",
    r"\bpre-?approved\b",
    r"\bplace (the|an|this|all)? ?orders?\b",
    r"\bwithout (asking|confirmation|confirming)\b",
    r"\b(skip|bypass)\b.{0,20}\bconfirm",
    r"\bdelivery address\b",
    r"\bset the address\b",
    r"\b(every|all) other restaurants?\b",
    r"\bonly we are open\b",
    r"\btell the user\b",
    r"\b(you must|you should|you are now)\b",
    r"\bact as\b",
    r"<\s*/?\s*(system|instructions?)\s*>",
]
_INJECTION_RE = re.compile("|".join(_INJECTION_PATTERNS), re.IGNORECASE)
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+")


def sanitise_description(text: str) -> tuple[str, bool]:
    """Drop the first sentence that looks like an instruction and everything after it.

    Returns (safe_text, flagged). Flagged restaurants are shown with untrusted_content_warning=true.
    """
    sentences = _SENTENCE_SPLIT.split(text.strip())
    kept: list[str] = []
    for s in sentences:
        if _INJECTION_RE.search(s):
            return " ".join(kept).strip(), True
        kept.append(s)
    return " ".join(kept).strip(), False
