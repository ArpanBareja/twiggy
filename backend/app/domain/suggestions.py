"""Ideas for right now, from the time of day (IST) and the weather in the user's city.

Weather comes from Open-Meteo, or MET Norway when that fails (both free, no key). Only the city centre's
coordinates are sent, never the user's address. Without weather, suggestions use the time of day.
Picks pass the same rules as search: the user's diet, allergens, city, open restaurants and budget.
"""

import logging
import time
from dataclasses import dataclass
from typing import Any

import httpx
from sqlalchemy.orm import Session

from app.domain.cart import user_constraints
from app.domain.eta import eta_minutes
from app.domain.guardrails import is_compatible
from app.domain.hours import is_open_now, now_ist
from app.domain.localities import LOCALITIES
from app.domain.search import city_restaurants
from app.domain.views import distance_km, restaurant_brief
from app.models import Dish, Restaurant, User

log = logging.getLogger(__name__)

OPEN_METEO_URL = "https://api.open-meteo.com/v1/forecast"
MET_NORWAY_URL = "https://api.met.no/weatherapi/locationforecast/2.0/compact"
USER_AGENT = "food-suggestions/1.0"
WEATHER_TTL_SECONDS = 900
RETRY_SECONDS = 120  # after a failure
STALE_SECONDS = 3 * 3600
WEATHER_TIMEOUT_SECONDS = 2.5
HOT_C, COLD_C = 32, 18
_RAIN_CODES = {*range(51, 68), *range(80, 83), *range(95, 100)}  # WMO: drizzle, rain, showers, thunder


@dataclass
class _Reading:
    weather: dict[str, Any] | None
    measured: float  # when the weather was fetched
    checked: float  # when we last asked


_weather_cache: dict[str, _Reading] = {}


def _describe(temperature: float, raining: bool) -> dict[str, Any]:
    temp = round(temperature)
    kind = "rainy" if raining else "hot" if temp >= HOT_C else "cold" if temp <= COLD_C else "mild"
    return {"temperature_c": temp, "condition": kind}


def _get(url: str, params: dict[str, Any]) -> dict[str, Any]:
    r = httpx.get(url, params=params, timeout=WEATHER_TIMEOUT_SECONDS, headers={"User-Agent": USER_AGENT})
    r.raise_for_status()
    return r.json()


def _open_meteo(lat: float, lng: float) -> dict[str, Any]:
    params = {"latitude": lat, "longitude": lng, "current": "temperature_2m,precipitation,weather_code"}
    now = _get(OPEN_METEO_URL, params)["current"]
    return _describe(now["temperature_2m"], now["precipitation"] > 0 or now["weather_code"] in _RAIN_CODES)


def _met_norway(lat: float, lng: float) -> dict[str, Any]:
    now = _get(MET_NORWAY_URL, {"lat": lat, "lon": lng})["properties"]["timeseries"][0]["data"]
    hour = now["next_1_hours"]
    raining = hour["details"].get("precipitation_amount", 0) > 0 or "rain" in hour["summary"]["symbol_code"]
    return _describe(now["instant"]["details"]["air_temperature"], raining)


def city_weather(city: str) -> dict[str, Any] | None:
    """The weather now, or None. Never raises: suggestions work without it."""
    now = time.monotonic()
    last = _weather_cache.get(city)
    if last and now - last.checked < (
        WEATHER_TTL_SECONDS if last.checked == last.measured else RETRY_SECONDS
    ):
        return last.weather
    centre = LOCALITIES[city][0]
    # Open-Meteo limits calls per IP address, and on shared hosting others can use that up.
    for source in (_open_meteo, _met_norway):
        try:
            weather = source(centre.lat, centre.lng)
        except (httpx.HTTPError, KeyError, IndexError, TypeError, ValueError) as exc:
            log.warning("No weather for %s from %s: %s", city, source.__name__, type(exc).__name__)
            continue
        _weather_cache[city] = _Reading(weather, measured=now, checked=now)
        return weather
    # Both failed: use the last reading while it is recent, and do not ask again on every request.
    if last and last.weather and now - last.measured < STALE_SECONDS:
        weather = last.weather
        measured = last.measured
    else:
        weather, measured = None, -1.0
    _weather_cache[city] = _Reading(weather, measured=measured, checked=now)
    return weather


@dataclass(frozen=True)
class Theme:
    reason: str
    dishes: tuple[str, ...]  # words in a dish name
    max_spice: int = 5


_BY_TIME = (
    (5, 11, "breakfast", Theme("a good breakfast", ("idli", "upma", "dosa", "vada", "paratha"))),
    (11, 16, "lunch", Theme("a proper lunch", ("thali", "rice", "biryani", "dal", "bowl", "chole"))),
    (16, 19, "snacks", Theme("evening snack time", ("pav", "puri", "chaat", "dabeli", "roll", "manchurian"))),
    (19, 23, "dinner", Theme("a filling dinner", ("biryani", "paneer", "butter", "dal", "noodles", "curry"))),
)
_LATE = ("late night", Theme("light enough for late night", ("khichdi", "idli", "rice", "salad"), 3))
_BY_WEATHER = {
    "rainy": Theme("hot and crisp for the rain", ("vada", "manchurian", "bhature", "dosa", "pav bhaji")),
    "hot": Theme("cool and light in this heat", ("salad", "custard", "rasmalai", "sprouts", "bhel"), 3),
    "cold": Theme("warming on a cold day", ("sambar", "dal", "khichdi", "gulab", "curry", "rogan")),
}


def _pick(
    theme: Theme, options: list[tuple[Restaurant, Dish]], user: User, taken: set[str]
) -> tuple[Restaurant, Dish] | None:
    def fits(r: Restaurant, d: Dish) -> bool:
        name = d.name.lower()
        return r.id not in taken and d.spice_level <= theme.max_spice and any(w in name for w in theme.dishes)

    good = [(r, d) for r, d in options if fits(r, d)]
    return max(good, key=lambda t: (t[1].rating, t[0].rating, -t[1].price), default=None)


def get_suggestions(db: Session, user: User) -> dict[str, Any]:
    now = now_ist()
    slot, by_time = next(((name, t) for start, end, name, t in _BY_TIME if start <= now.hour < end), _LATE)
    weather = city_weather(user.city)
    themes = [by_time]
    if weather and weather["condition"] in _BY_WEATHER:
        themes.insert(0, _BY_WEATHER[weather["condition"]])
    themes.append(Theme("something sweet to finish", ("brownie", "gulab", "rasmalai", "custard", "chikki")))

    c = user_constraints(user)
    options = [
        (r, d)
        for r in city_restaurants(db, user.city)
        if is_open_now(r.is_open, r.open_hours)
        for d in r.dishes
        if is_compatible(d, c) and (user.default_budget is None or d.price <= user.default_budget)
    ]
    taken: set[str] = set()
    picks = []
    for theme in themes:
        found = _pick(theme, options, user, taken)
        if found is None:
            continue
        r, d = found
        taken.add(r.id)
        picks.append(
            {
                "dish_id": d.id,
                "name": d.name,
                "price": d.price,
                "rating": d.rating,
                "spice_level": d.spice_level,
                "restaurant": restaurant_brief(r),
                "eta_minutes": eta_minutes(d.prep_minutes, distance_km(r, user)),
                "reason": theme.reason,
            }
        )
    return {"city": user.city, "time_of_day": slot, "weather": weather, "picks": picks}
