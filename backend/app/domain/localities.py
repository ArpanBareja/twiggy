"""Delivery address presets.

Users pick a locality from a fixed list per city. That needs no geocoding API and makes ETAs
deterministic. "City Centre" sits at the centroid of the city's restaurants and is the default
address for new and eval users.
"""

import re
from dataclasses import dataclass

from rapidfuzz import fuzz

from app.domain.errors import DomainError


@dataclass(frozen=True)
class Locality:
    name: str
    lat: float
    lng: float


CITY_CENTRE = "City Centre"

LOCALITIES: dict[str, list[Locality]] = {
    "Bengaluru": [
        Locality(CITY_CENTRE, 12.9680, 77.5871),
        Locality("Koramangala", 12.9352, 77.6245),
        Locality("Indiranagar", 12.9719, 77.6412),
        Locality("HSR Layout", 12.9116, 77.6474),
        Locality("Jayanagar", 12.9308, 77.5838),
        Locality("Malleshwaram", 13.0035, 77.5710),
    ],
    "Mumbai": [
        Locality(CITY_CENTRE, 19.0590, 72.8782),
        Locality("Bandra West", 19.0596, 72.8295),
        Locality("Andheri East", 19.1136, 72.8697),
        Locality("Powai", 19.1176, 72.9060),
        Locality("Lower Parel", 18.9986, 72.8302),
        Locality("Chembur", 19.0522, 72.9005),
    ],
    "Delhi": [
        Locality(CITY_CENTRE, 28.6225, 77.2146),
        Locality("Connaught Place", 28.6315, 77.2167),
        Locality("Hauz Khas", 28.5494, 77.2001),
        Locality("Lajpat Nagar", 28.5677, 77.2433),
        Locality("Karol Bagh", 28.6519, 77.1909),
        Locality("Saket", 28.5245, 77.2066),
    ],
    "Hyderabad": [
        Locality(CITY_CENTRE, 17.3892, 78.4804),
        Locality("Banjara Hills", 17.4126, 78.4482),
        Locality("Secunderabad", 17.4399, 78.4983),
        Locality("Jubilee Hills", 17.4325, 78.4073),
        Locality("Charminar", 17.3616, 78.4747),
        Locality("Dilsukhnagar", 17.3688, 78.5247),
    ],
    "Chennai": [
        Locality(CITY_CENTRE, 13.0689, 80.2747),
        Locality("T. Nagar", 13.0418, 80.2341),
        Locality("Mylapore", 13.0368, 80.2676),
        Locality("Anna Nagar", 13.0850, 80.2101),
        Locality("Egmore", 13.0732, 80.2609),
        Locality("Royapuram", 13.1137, 80.2954),
    ],
    "Pune": [
        Locality(CITY_CENTRE, 18.5116, 73.8745),
        Locality("Koregaon Park", 18.5362, 73.8940),
        Locality("Kothrud", 18.5074, 73.8077),
        Locality("Shivajinagar", 18.5308, 73.8475),
        Locality("Viman Nagar", 18.5679, 73.9143),
        Locality("Hadapsar", 18.5089, 73.9260),
    ],
}

CITIES = list(LOCALITIES)

_CITY_ALIASES = {
    "bangalore": "Bengaluru",
    "bengaluru": "Bengaluru",
    "blr": "Bengaluru",
    "mumbai": "Mumbai",
    "bombay": "Mumbai",
    "delhi": "Delhi",
    "new delhi": "Delhi",
    "hyderabad": "Hyderabad",
    "chennai": "Chennai",
    "madras": "Chennai",
    "pune": "Pune",
    "poona": "Pune",
}


def normalise_city(city: str) -> str | None:
    return _CITY_ALIASES.get(city.strip().lower())


def _key(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower())


_LOCALITY_ALIASES = {
    "centre": CITY_CENTRE,
    "center": CITY_CENTRE,
    "citycenter": CITY_CENTRE,
    "hsr": "HSR Layout",
    "tnagar": "T. Nagar",
    "cp": "Connaught Place",
    "bandra": "Bandra West",
    "andheri": "Andheri East",
    "kp": "Koregaon Park",
}


def find_locality(city: str, name: str | None) -> Locality:
    """Return the named locality in the city (or the city centre when no name is given).

    Matching ignores case, spaces and punctuation and tolerates small typos. An unknown name raises
    INVALID_LOCALITY with the valid options, instead of silently falling back to the city centre.
    """
    options = LOCALITIES[city]
    if name is None or not name.strip():
        return options[0]
    key = _key(name)
    alias = _LOCALITY_ALIASES.get(key)
    for loc in options:
        if _key(loc.name) == key or loc.name == alias:
            return loc
    best_score, best = max(((fuzz.ratio(key, _key(loc.name)), loc) for loc in options), key=lambda t: t[0])
    if best_score >= 85:
        return best
    raise DomainError(
        "INVALID_LOCALITY",
        f"Unknown locality {name!r} in {city}. Choose one of: {', '.join(loc.name for loc in options)}.",
        details={"city": city, "localities": [loc.name for loc in options]},
        http_status=422,
    )
