from __future__ import annotations

from itertools import pairwise, product

import pytest

from cobito._queue_logic import (
    MAX_RECEIVE_BACKOFF_SECONDS,
    RENEW_EVERY_SECONDS,
    VISIBILITY_SECONDS,
    queue_region,
    receive_backoff_seconds,
    scopes_from_header,
)


def test_the_wait_doubles_from_a_second_and_stays_at_a_minute():
    waits = [receive_backoff_seconds(failures) for failures in range(1, 10_000)]

    assert waits[0] == 1
    assert MAX_RECEIVE_BACKOFF_SECONDS == 60
    for wait, longer in pairwise(waits):
        assert longer == 2 * wait or (longer == 60 and 2 * wait > 60)


def test_a_message_is_renewed_well_before_it_would_reappear():
    # Two renewals fit in one hidden period, so one slow or failed renewal
    # does not let the message reappear while it is answered.
    assert RENEW_EVERY_SECONDS * 2 < VISIBILITY_SECONDS


REGIONS = ("us-east-1", "ap-northeast-1", "cn-north-1", "us-gov-west-1")
SCHEMES = {"https://": True, "http://": False, "": False}
SERVICES = {"sqs.": True, "sns.": False, "": False}
DOMAINS = {
    ".amazonaws.com/": True,
    ".amazonaws.com.cn/": True,
    ".amazonaws.com": False,
    ".amazonaws.com.evil.example/": False,
    ".example.com/": False,
}


def test_the_region_is_read_from_a_queue_url_and_from_nothing_else():
    for scheme, service, region, domain, queue in product(
        SCHEMES, SERVICES, REGIONS, DOMAINS, ("123456789012/q", "123456789012/q.fifo")
    ):
        url = f"{scheme}{service}{region}{domain}{queue}"
        if SCHEMES[scheme] and SERVICES[service] and DOMAINS[domain]:
            assert queue_region(url) == region
        else:
            with pytest.raises(ValueError, match="not an SQS queue URL") as refused:
                queue_region(url)
            assert repr(url) in str(refused.value)


def test_scopes_are_those_between_the_commas_in_order():
    scopes = ("chat:write", "files:read", "im:history")
    for count in range(4):
        for listed in product(scopes, repeat=count):
            for comma, around in product((",", ", ", " ,", ",,"), ("", " ", ",")):
                header = around + comma.join(listed) + around
                assert scopes_from_header(header) == list(listed), header
