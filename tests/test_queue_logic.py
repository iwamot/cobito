from __future__ import annotations

import pytest

from cobito._queue_logic import (
    ReceivedMessage,
    ReceiveMessageResponse,
    messages_to_receive,
    queue_region,
    receive_backoff_seconds,
    received_messages,
    scopes_from_header,
)


@pytest.mark.parametrize(
    ("in_flight", "max_in_flight", "expected"),
    [
        (0, 1, 1),
        (3, 5, 2),
        (4, 5, 1),
        (5, 5, 0),
        (6, 5, 0),
        # SQS gives ten at most.
        (0, 10, 10),
        (0, 25, 10),
        (15, 25, 10),
        (16, 25, 9),
        # There is always room for one.
        (0, 0, 1),
        (0, -2, 1),
        (1, 0, 0),
    ],
)
def test_messages_to_receive(in_flight: int, max_in_flight: int, expected: int):
    assert messages_to_receive(in_flight, max_in_flight) == expected


@pytest.mark.parametrize(
    ("failures", "expected"),
    [
        (1, 1),
        (2, 2),
        (3, 4),
        (4, 8),
        (5, 16),
        (6, 32),
        (7, 60),
        (8, 60),
        (10_000, 60),
    ],
)
def test_receive_backoff_seconds(failures: int, expected: int):
    assert receive_backoff_seconds(failures) == expected


@pytest.mark.parametrize(
    ("queue_url", "expected"),
    [
        ("https://sqs.us-east-1.amazonaws.com/123456789012/q", "us-east-1"),
        ("https://sqs.ap-northeast-1.amazonaws.com/1/q.fifo", "ap-northeast-1"),
        ("https://sqs.us-gov-west-1.amazonaws.com/1/q", "us-gov-west-1"),
        ("https://sqs.cn-north-1.amazonaws.com.cn/1/q", "cn-north-1"),
    ],
)
def test_queue_region(queue_url: str, expected: str):
    assert queue_region(queue_url) == expected


@pytest.mark.parametrize(
    ("queue_url", "message"),
    [
        (
            "http://sqs.us-east-1.amazonaws.com/1/q",
            (
                "not an SQS queue URL (https://sqs.<region>.amazonaws.com/...): "
                "'http://sqs.us-east-1.amazonaws.com/1/q'"
            ),
        ),
        (
            "sqs.us-east-1.amazonaws.com/1/q",
            (
                "not an SQS queue URL (https://sqs.<region>.amazonaws.com/...): "
                "'sqs.us-east-1.amazonaws.com/1/q'"
            ),
        ),
        # Another service, and none.
        (
            "https://sns.us-east-1.amazonaws.com/1/q",
            (
                "not an SQS queue URL (https://sqs.<region>.amazonaws.com/...): "
                "'https://sns.us-east-1.amazonaws.com/1/q'"
            ),
        ),
        (
            "https://us-east-1.amazonaws.com/1/q",
            (
                "not an SQS queue URL (https://sqs.<region>.amazonaws.com/...): "
                "'https://us-east-1.amazonaws.com/1/q'"
            ),
        ),
        # A host that is not AWS's, or without its end.
        (
            "https://sqs.us-east-1.amazonaws.com.evil.example/1/q",
            (
                "not an SQS queue URL (https://sqs.<region>.amazonaws.com/...): "
                "'https://sqs.us-east-1.amazonaws.com.evil.example/1/q'"
            ),
        ),
        (
            "https://sqs.us-east-1.example.com/1/q",
            (
                "not an SQS queue URL (https://sqs.<region>.amazonaws.com/...): "
                "'https://sqs.us-east-1.example.com/1/q'"
            ),
        ),
        (
            "https://sqs.us-east-1.amazonaws.com",
            (
                "not an SQS queue URL (https://sqs.<region>.amazonaws.com/...): "
                "'https://sqs.us-east-1.amazonaws.com'"
            ),
        ),
    ],
)
def test_queue_region_of_anything_else(queue_url: str, message: str):
    refused = queue_region(queue_url)

    assert isinstance(refused, ValueError)
    assert str(refused) == message


@pytest.mark.parametrize(
    ("header", "expected"),
    [
        ("chat:write", ["chat:write"]),
        ("chat:write,files:read", ["chat:write", "files:read"]),
        ("files:read, chat:write ,im:read", ["files:read", "chat:write", "im:read"]),
        (" ,chat:write,,files:read, ", ["chat:write", "files:read"]),
        ("chat:write,chat:write", ["chat:write", "chat:write"]),
        ("", []),
        (" ", []),
        (",", []),
    ],
)
def test_scopes_from_header(header: str, expected: list[str]):
    assert scopes_from_header(header) == expected


ONE: ReceivedMessage = {"ReceiptHandle": "r1", "Body": "{}"}
TWO: ReceivedMessage = {"ReceiptHandle": "r2", "Body": "x"}
NO_BODY: ReceivedMessage = {"ReceiptHandle": "r3", "Body": ""}


@pytest.mark.parametrize(
    ("response", "expected"),
    [
        ({"Messages": [ONE, TWO]}, [ONE, TWO]),
        ({"Messages": [TWO, ONE, ONE]}, [TWO, ONE, ONE]),
        # Only what is read of a message is given.
        ({"Messages": [{**ONE, "MessageId": "m1"}]}, [ONE]),
        # The receive came back empty.
        ({}, []),
        ({"Messages": []}, []),
        ({"Messages": None}, []),
        ({"Messages": "x"}, []),
        ({"Messages": {}}, []),
        # One without a body has an empty one.
        ({"Messages": [{"ReceiptHandle": "r3"}, ONE]}, [NO_BODY, ONE]),
        ({"Messages": [{"ReceiptHandle": "r3", "Body": None}, ONE]}, [NO_BODY, ONE]),
        ({"Messages": [{"ReceiptHandle": "r3", "Body": ["x"]}, ONE]}, [NO_BODY, ONE]),
        # One without a receipt handle is left out.
        ({"Messages": [{"Body": "{}"}, ONE]}, [ONE]),
        ({"Messages": [{"Body": "{}", "ReceiptHandle": None}, ONE]}, [ONE]),
        ({"Messages": [{"Body": "{}", "ReceiptHandle": 1}, ONE]}, [ONE]),
        ({"Messages": [{}, None, "x", ["x"], ONE]}, [ONE]),
    ],
)
def test_received_messages(
    response: ReceiveMessageResponse, expected: list[ReceivedMessage]
):
    assert received_messages(response) == expected
