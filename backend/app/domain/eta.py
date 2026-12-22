"""Delivery ETA.

ETA (minutes) = slowest item's prep_minutes + travel time.
Travel time   = haversine distance x 1.3 (road factor) / 20 km/h, rounded up to a whole minute.
"""

import math

ROAD_FACTOR = 1.3
RIDER_SPEED_KMPH = 20.0
EARTH_RADIUS_KM = 6371.0


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = p2 - p1
    dl = math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * EARTH_RADIUS_KM * math.asin(math.sqrt(a))


def travel_minutes(distance_km: float) -> int:
    return max(1, math.ceil(distance_km * ROAD_FACTOR / RIDER_SPEED_KMPH * 60))


def eta_minutes(prep_minutes: int, distance_km: float) -> int:
    return prep_minutes + travel_minutes(distance_km)
