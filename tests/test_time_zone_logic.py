from __future__ import annotations

from datetime import UTC, timedelta, timezone, tzinfo
from zoneinfo import ZoneInfo

import pytest

from cobito._time_zone_logic import time_zone_or_utc

NO_OFFSET = timezone(timedelta(0))


@pytest.mark.parametrize(
    ("found", "expected"),
    [
        (ZoneInfo("Asia/Tokyo"), ZoneInfo("Asia/Tokyo")),
        (ZoneInfo("GMT"), ZoneInfo("GMT")),
        (NO_OFFSET, NO_OFFSET),
        (UTC, UTC),
        (None, UTC),
    ],
)
def test_time_zone_or_utc(found: tzinfo | None, expected: tzinfo):
    assert time_zone_or_utc(found) is expected
