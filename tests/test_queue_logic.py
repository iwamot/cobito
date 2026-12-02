from __future__ import annotations

from cobito._queue_logic import (
    MAX_RECEIVE_BACKOFF_SECONDS,
    RENEW_EVERY_SECONDS,
    VISIBILITY_SECONDS,
    receive_backoff_seconds,
)


def test_the_wait_doubles_from_a_second_up_to_a_minute():
    waits = [receive_backoff_seconds(failures) for failures in range(1, 10)]

    assert waits == [1, 2, 4, 8, 16, 32, 60, 60, 60]


def test_the_wait_never_passes_a_minute_however_long_the_failures_go_on():
    waits = [receive_backoff_seconds(failures) for failures in range(1, 10_000)]

    assert max(waits) == MAX_RECEIVE_BACKOFF_SECONDS
    assert waits == sorted(waits)


def test_a_message_is_renewed_well_before_it_would_reappear():
    # Two renewals fit in one hidden period, so one slow or failed renewal
    # does not let the message reappear while it is answered.
    assert RENEW_EVERY_SECONDS * 2 < VISIBILITY_SECONDS
