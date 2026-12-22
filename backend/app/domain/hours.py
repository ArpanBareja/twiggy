"""Opening hours, evaluated in IST. Handles windows that cross midnight (e.g. 18:00-02:00)."""

from datetime import datetime, time
from zoneinfo import ZoneInfo

from app.config import get_settings

IST = ZoneInfo("Asia/Kolkata")


def now_ist() -> datetime:
    return datetime.now(IST)


def parse_hours(open_hours: str) -> tuple[time, time]:
    start_s, end_s = open_hours.split("-")
    return time.fromisoformat(start_s.strip()), time.fromisoformat(end_s.strip())


def is_within_hours(open_hours: str, t: time) -> bool:
    start, end = parse_hours(open_hours)
    if start == end:  # open all day
        return True
    if start < end:
        return start <= t < end
    # Overnight window: open from `start` until midnight and from midnight until `end`.
    return t >= start or t < end


def is_open_now(
    is_open: bool, open_hours: str, at: datetime | None = None, *, enforce_hours: bool | None = None
) -> bool:
    """A restaurant takes orders only if it is marked open AND the current IST time is in its hours.

    `is_open=false` always closes it. The hours check can be switched off with ENFORCE_OPENING_HOURS=false
    (e.g. so automated tests that run at night IST can still order from daytime restaurants).
    """
    if not is_open:
        return False
    if enforce_hours is None:
        enforce_hours = get_settings().enforce_opening_hours
    if not enforce_hours:
        return True
    at = (at or now_ist()).astimezone(IST)
    return is_within_hours(open_hours, at.time().replace(tzinfo=None))


def closed_reason(is_open: bool, open_hours: str) -> str:
    if not is_open:
        return "This restaurant is closed today and is not taking orders."
    start, _ = parse_hours(open_hours)
    return f"This restaurant is outside its opening hours ({open_hours} IST). It opens at {start:%H:%M}."
