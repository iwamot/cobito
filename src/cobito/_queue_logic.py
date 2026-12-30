"""Pure logic for taking requests off a queue.

A message stays on the queue, out of sight, while it is being answered, and
comes off once it is done with. Hidden but not removed, it holds back the
messages behind it in its FIFO message group, so the requests for one thread
are answered in the order they were sent. The time it stays hidden is renewed
while the answer runs, however long that is.
"""

from __future__ import annotations

import re
from typing import NotRequired, TypedDict

from cobito._fields_logic import entries_in, text_in

# How long a received message stays hidden from other receives, and how often
# that is renewed while it is answered. The renewal comes well inside the
# time, so a slow call to renew it does not let the message reappear.
VISIBILITY_SECONDS = 300
RENEW_EVERY_SECONDS = 120

# A receive waits this long for a message before coming back empty: the most
# SQS allows, so an idle queue costs the fewest requests.
WAIT_SECONDS = 20

# The most messages one receive takes, which is also SQS's cap.
MAX_MESSAGES_PER_RECEIVE = 10

# How long to wait before receiving again after receives keep failing.
MAX_RECEIVE_BACKOFF_SECONDS = 60


def messages_to_receive(in_flight: int, max_in_flight: int) -> int:
    """
    Say how many messages to ask the queue for.

    Args:
        in_flight (int): The messages being answered.
        max_in_flight (int): The most to be answered at once.

    Returns:
        int: As many as there is room for and one receive takes; 0 when there
            is no room.
    """
    room = max(max_in_flight, 1) - in_flight
    return max(0, min(room, MAX_MESSAGES_PER_RECEIVE))


def receive_backoff_seconds(failures: int) -> int:
    """
    Say how long to wait after a run of failed receives.

    Doubles from one second with each failure in a row, up to a minute, so a
    queue that cannot be read does not turn into a tight loop.

    Args:
        failures (int): The failed receives in a row so far, from 1.

    Returns:
        int: The seconds to wait before the next receive.
    """
    return min(MAX_RECEIVE_BACKOFF_SECONDS, 2 ** min(failures - 1, 16))


# A queue URL names its region in the host:
# https://sqs.<region>.amazonaws.com/<account>/<queue>.
_QUEUE_URL = re.compile(r"https://sqs\.([a-z0-9-]+)\.amazonaws\.com(?:\.cn)?/")


def queue_region(queue_url: str) -> str | ValueError:
    """
    Read the region an SQS queue URL is in, for the client that reads it.

    Args:
        queue_url (str): The queue's URL, as SQS gives it.

    Returns:
        str | ValueError: The region, such as `ap-northeast-1`; or the error,
            returned rather than raised, when it is not an SQS queue URL.
    """
    match = _QUEUE_URL.match(queue_url)
    if match is None:
        return ValueError(
            f"not an SQS queue URL (https://sqs.<region>.amazonaws.com/...): "
            f"{queue_url!r}"
        )
    return match[1]


def scopes_from_header(header: str) -> list[str]:
    """
    Read the scopes Slack lists in a response's `x-oauth-scopes` header.

    A queued request comes with none of the context a Slack event carries,
    so the bot's scopes are read from a call it makes, such as `auth.test`.

    Args:
        header (str): The header's value, comma-separated.

    Returns:
        list[str]: The scopes.
    """
    return [scope.strip() for scope in header.split(",") if scope.strip()]


class ReceivedMessage(TypedDict):
    """The part of a received SQS message this reads."""

    Body: str
    ReceiptHandle: str


class ReceiveMessageResponse(TypedDict):
    """The part of a ReceiveMessage response this reads.

    `Messages` is left out when the receive came back empty.
    """

    Messages: NotRequired[list[ReceivedMessage]]


def received_messages(response: ReceiveMessageResponse) -> list[ReceivedMessage]:
    """
    List the messages a receive brought.

    Args:
        response (ReceiveMessageResponse): What SQS answered, without
            `Messages` when there were none.

    Returns:
        list[ReceivedMessage]: The messages, in order. One without a body has
            an empty one, which is no request; one without a receipt handle is
            left out, as nothing can be done with it on the queue.
    """
    return [
        {"Body": text_in(message, "Body") or "", "ReceiptHandle": receipt}
        for message in entries_in(response, "Messages")
        if (receipt := text_in(message, "ReceiptHandle")) is not None
    ]
