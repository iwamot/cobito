from __future__ import annotations

from datetime import UTC, timedelta, timezone
from zoneinfo import ZoneInfo

from cobito._time_zone_logic import time_zone_or_utc


def test_the_time_zone_found_is_used_and_utc_when_none_was():
    for found in (UTC, ZoneInfo("Asia/Tokyo"), timezone(timedelta(0)), ZoneInfo("GMT")):
        assert time_zone_or_utc(found) is found
    assert time_zone_or_utc(None) is UTC
