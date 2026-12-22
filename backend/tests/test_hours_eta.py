from datetime import datetime, time

import pytest

from app.domain.eta import eta_minutes, haversine_km, travel_minutes
from app.domain.hours import IST, is_open_now, is_within_hours


@pytest.mark.parametrize(
    "t,expected",
    [(time(9, 59), False), (time(10, 0), True), (time(22, 59), True), (time(23, 0), False)],
)
def test_daytime_window(t, expected):
    assert is_within_hours("10:00-23:00", t) is expected


@pytest.mark.parametrize(
    "t,expected",
    [
        (time(17, 59), False),
        (time(18, 0), True),
        (time(23, 30), True),
        (time(0, 30), True),
        (time(1, 59), True),
        (time(2, 0), False),
        (time(12, 0), False),
    ],
)
def test_overnight_window(t, expected):
    assert is_within_hours("18:00-02:00", t) is expected


def test_is_open_false_overrides_hours():
    noon = datetime(2026, 12, 23, 12, 0, tzinfo=IST)
    assert is_open_now(True, "10:00-23:00", noon)
    assert not is_open_now(False, "10:00-23:00", noon)


def test_hours_check_can_be_disabled_but_is_open_false_still_closes():
    three_am = datetime(2026, 12, 23, 3, 0, tzinfo=IST)
    assert not is_open_now(True, "10:00-23:00", three_am, enforce_hours=True)
    assert is_open_now(True, "10:00-23:00", three_am, enforce_hours=False)
    assert not is_open_now(False, "10:00-23:00", three_am, enforce_hours=False)


def test_is_open_uses_ist_even_for_utc_input():
    # 20:00 UTC == 01:30 IST next day: an overnight restaurant is open, a daytime one is closed.
    utc_evening = datetime.fromisoformat("2026-12-23T20:00:00+00:00")
    assert is_open_now(True, "18:00-02:00", utc_evening)
    assert not is_open_now(True, "10:00-23:00", utc_evening)


def test_haversine_known_distance():
    # Bengaluru MG Road to Koramangala is roughly 4.6 km as the crow flies.
    assert 4.0 < haversine_km(12.9756, 77.6066, 12.9352, 77.6245) < 5.2


def test_eta_formula():
    assert travel_minutes(0) == 1
    assert travel_minutes(5) == 20  # 5 * 1.3 / 20 * 60 = 19.5 -> 20
    assert eta_minutes(15, 5) == 35
