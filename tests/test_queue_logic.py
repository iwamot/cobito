from __future__ import annotations

from itertools import pairwise, product
from typing import cast

from cobito._queue_logic import (
    MAX_MESSAGES_PER_RECEIVE,
    MAX_RECEIVE_BACKOFF_SECONDS,
    ReceivedMessage,
    ReceiveMessageResponse,
    messages_to_receive,
    queue_region,
    receive_backoff_seconds,
    received_messages,
    scopes_from_header,
)


def test_the_wait_doubles_from_a_second_and_stays_at_a_minute():
    waits = [receive_backoff_seconds(failures) for failures in range(1, 10_000)]

    assert waits[0] == 1
    assert MAX_RECEIVE_BACKOFF_SECONDS == 60
    for wait, longer in pairwise(waits):
        assert longer == 2 * wait or (longer == 60 and 2 * wait > 60)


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
            refused = queue_region(url)
            assert isinstance(refused, ValueError)
            assert "not an SQS queue URL" in str(refused)
            assert repr(url) in str(refused)


def test_scopes_are_those_between_the_commas_in_order():
    scopes = ("chat:write", "files:read", "im:history")
    for count in range(4):
        for listed in product(scopes, repeat=count):
            for comma, around in product((",", ", ", " ,", ",,"), ("", " ", ",")):
                header = around + comma.join(listed) + around
                assert scopes_from_header(header) == list(listed), header


def test_as_many_messages_are_asked_for_as_there_is_room_and_sqs_allows():
    assert MAX_MESSAGES_PER_RECEIVE == 10
    for most in range(1, 25):
        for in_flight in range(most + 1):
            count = messages_to_receive(in_flight, most)
            assert 0 <= count <= 10
            assert in_flight + count <= most
            # No fewer than could be: one more would be too many.
            assert count == 10 or in_flight + count == most


def test_a_receive_brings_its_messages_in_order_or_none():
    kinds: list[ReceivedMessage] = [
        {"ReceiptHandle": handle, "Body": "{}"} for handle in ("r1", "r2")
    ]
    for count in range(4):
        for messages in product(kinds, repeat=count):
            assert received_messages({"Messages": list(messages)}) == list(messages)
    assert received_messages({}) == []


def test_an_odd_message_has_an_empty_body_or_is_left_out_and_the_rest_come():
    good = {"ReceiptHandle": "r1", "Body": "{}"}
    odd_values: list = [None, 1, ["x"], {}]
    without_body = [{"ReceiptHandle": "r2"}]
    without_body += [{"ReceiptHandle": "r2", "Body": odd} for odd in odd_values]
    for odd in without_body:
        response: dict = {"Messages": [odd, good]}
        read = received_messages(cast("ReceiveMessageResponse", response))
        assert read == [{"ReceiptHandle": "r2", "Body": ""}, good]
    without_receipt = [{"Body": "{}"}, {}, *odd_values]
    without_receipt += [{"Body": "{}", "ReceiptHandle": odd} for odd in odd_values]
    for odd in without_receipt:
        response = {"Messages": [odd, good]}
        assert received_messages(cast("ReceiveMessageResponse", response)) == [good]
    for odd in (None, "x", 1, {}):
        response = {"Messages": odd}
        assert received_messages(cast("ReceiveMessageResponse", response)) == []


def test_there_is_always_room_for_one_message_and_never_for_fewer_than_none():
    for in_flight, limit in product(range(15), range(-2, 15)):
        count = messages_to_receive(in_flight, limit)
        assert 0 <= count <= MAX_MESSAGES_PER_RECEIVE
        assert (count > 0) == (in_flight < max(limit, 1))
