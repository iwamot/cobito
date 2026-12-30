"""Pure logic for which time zone to use."""

from __future__ import annotations

from datetime import UTC, tzinfo


def time_zone_or_utc(found: tzinfo | None) -> tzinfo:
    """
    Choose the time zone to use by what was found.

    Args:
        found (tzinfo | None): The time zone found; None when none was.

    Returns:
        tzinfo: That time zone, or UTC.
    """
    return UTC if found is None else found
