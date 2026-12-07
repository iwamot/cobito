from __future__ import annotations

import pytest

from cobito._queue_logic import (
    MAX_RECEIVE_BACKOFF_SECONDS,
    RENEW_EVERY_SECONDS,
    VISIBILITY_SECONDS,
    queue_region,
    receive_backoff_seconds,
    scopes_from_header,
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


@pytest.mark.parametrize(
    "url, region",
    [
        (
            "https://sqs.ap-northeast-1.amazonaws.com/123456789012/requests.fifo",
            "ap-northeast-1",
        ),
        ("https://sqs.us-east-1.amazonaws.com/123456789012/q", "us-east-1"),
        ("https://sqs.cn-north-1.amazonaws.com.cn/123456789012/q.fifo", "cn-north-1"),
    ],
)
def test_the_region_is_read_from_the_queue_url(url, region):
    assert queue_region(url) == region


@pytest.mark.parametrize(
    "url",
    [
        "requests.fifo",
        "arn:aws:sqs:ap-northeast-1:123456789012:requests.fifo",
        "https://example.com/123456789012/requests.fifo",
    ],
)
def test_what_is_not_a_queue_url_is_refused_naming_it(url):
    with pytest.raises(ValueError, match="not an SQS queue URL") as refused:
        queue_region(url)

    assert repr(url) in str(refused.value)


@pytest.mark.parametrize(
    "header, scopes",
    [
        ("chat:write,files:read", ["chat:write", "files:read"]),
        ("chat:write, files:read", ["chat:write", "files:read"]),
        ("", []),
    ],
)
def test_scopes_are_read_from_the_header(header, scopes):
    assert scopes_from_header(header) == scopes
