"""Finding a time zone in what the machine knows of them."""

from __future__ import annotations

from datetime import tzinfo
from zoneinfo import ZoneInfo

from cobito._time_zone_logic import time_zone_or_utc


def find_time_zone(name: str | None) -> tzinfo:
    """
    Find a time zone by its name.

    Args:
        name (str | None): Its IANA name, such as `users.info`'s `tz`.

    Returns:
        tzinfo: The time zone; UTC for no name, or for one that names none.
    """
    if name is None:
        return time_zone_or_utc(None)
    return time_zone_or_utc(_look_up(name))


def _look_up(name: str) -> tzinfo | None:
    """Look a time zone up by its name; None when there is none by it."""
    try:
        return ZoneInfo(name)
    except (KeyError, ValueError, OSError):
        return None
