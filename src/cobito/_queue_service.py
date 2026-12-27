"""Taking requests off a queue and answering them in Slack.

The queue is Amazon SQS, read through a client the caller makes (boto3's,
say), so cobito leaves the AWS SDK, the credentials, and the region to the
app. A FIFO queue is assumed: its message groups are what keep the requests
for one thread in order.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Awaitable, Callable
from typing import Protocol

from slack_sdk.web.async_client import AsyncWebClient

from cobito._queue_logic import (
    MAX_MESSAGES_PER_RECEIVE,
    RENEW_EVERY_SECONDS,
    VISIBILITY_SECONDS,
    WAIT_SECONDS,
    ReceivedMessage,
    ReceiveMessageResponse,
    receive_backoff_seconds,
)
from cobito._requests_logic import NotARequestError, QueuedRequest, parse_queued_request
from cobito._requests_service import post_opening

logger = logging.getLogger(__name__)

Answer = Callable[[QueuedRequest, str], Awaitable[None]]


class QueueClient(Protocol):
    """The SQS calls the polling makes, as a boto3 client has them.

    Each takes the AWS API's own keyword arguments (`QueueUrl`,
    `ReceiptHandle`, and so on).
    """

    def receive_message(self, **kwargs: str | int) -> ReceiveMessageResponse:
        """Receive messages, waiting for them up to `WaitTimeSeconds`."""
        ...

    def change_message_visibility(self, **kwargs: str | int) -> object:
        """Keep a received message hidden for `VisibilityTimeout` more seconds."""
        ...

    def delete_message(self, **kwargs: str | int) -> object:
        """Take a received message off the queue."""
        ...


async def answer_queued_message(
    client: AsyncWebClient, body: str, answer: Answer
) -> bool:
    """
    Answer one queued message, and tell whether it is done with.

    It is done with unless the opening post could not be made: a body that is
    not a request never will be, and once the opening is posted, delivering
    the message again would answer it twice. Only a failure before anything
    was posted leaves it to be delivered again.

    Args:
        client (AsyncWebClient): The Slack Web API client.
        body (str): The message body.
        answer (Answer): Streams the reply into the thread, given the request
            and the thread's timestamp; it reports its own failures in the
            thread, as a reply to a mention does.

    Returns:
        bool: True when the message is done with and comes off the queue;
            False when it is to be delivered again.
    """
    try:
        request = parse_queued_request(body)
    except NotARequestError:
        logger.exception("Dropping a queued message that is not a request")
        return True
    try:
        thread_ts = await post_opening(client, request)
    except Exception:
        logger.exception(
            "Could not open the answer to a queued request; it will be delivered again"
        )
        return False
    try:
        await answer(request, thread_ts)
    except Exception:
        logger.exception("The answer to a queued request failed")
    return True


async def poll_queue(
    sqs: QueueClient,
    queue_url: str,
    client: AsyncWebClient,
    answer: Answer,
    *,
    max_in_flight: int = MAX_MESSAGES_PER_RECEIVE,
) -> None:
    """
    Answer the requests that arrive on a queue, until cancelled.

    Each receive waits up to 20 seconds for a message, so a request is taken
    up as soon as it arrives and an idle queue costs few calls. Each message
    is answered on a task of its own while receiving goes on, at most
    `max_in_flight` at a time. A message stays hidden while it is answered,
    renewed as long as that takes, and comes off the queue when it is done
    with (`answer_queued_message`). Receives that fail are tried again after
    a wait that doubles up to a minute.

    Cancelling stops the receiving and the answers under way. Their messages
    are not taken off the queue, so it delivers them again once their hidden
    time runs out, and an answer that had begun is begun again.

    Args:
        sqs (QueueClient): An SQS client, such as boto3's.
        queue_url (str): The queue's URL.
        client (AsyncWebClient): The Slack Web API client.
        answer (Answer): Streams the reply into the thread
            (see `answer_queued_message`).
        max_in_flight (int): The most messages answered at once.
    """
    in_flight: set[asyncio.Task[None]] = set()
    failures = 0
    try:
        while True:
            room = max_in_flight - len(in_flight)
            if room <= 0:
                await asyncio.wait(in_flight, return_when=asyncio.FIRST_COMPLETED)
                continue
            try:
                response = await asyncio.to_thread(
                    sqs.receive_message,
                    QueueUrl=queue_url,
                    MaxNumberOfMessages=min(room, MAX_MESSAGES_PER_RECEIVE),
                    WaitTimeSeconds=WAIT_SECONDS,
                    VisibilityTimeout=VISIBILITY_SECONDS,
                )
            except Exception:
                failures += 1
                delay = receive_backoff_seconds(failures)
                logger.exception(
                    "Could not receive from the queue; trying again in %ds", delay
                )
                await asyncio.sleep(delay)
                continue
            failures = 0
            for message in response.get("Messages", []):
                task = asyncio.create_task(
                    _answer_and_settle(sqs, queue_url, client, answer, message)
                )
                in_flight.add(task)
                task.add_done_callback(in_flight.discard)
    finally:
        for task in in_flight:
            task.cancel()


async def _answer_and_settle(
    sqs: QueueClient,
    queue_url: str,
    client: AsyncWebClient,
    answer: Answer,
    message: ReceivedMessage,
) -> None:
    """Answer one message, keeping it hidden meanwhile, then settle it."""
    receipt = message["ReceiptHandle"]
    renewing = asyncio.create_task(_keep_hidden(sqs, queue_url, receipt))
    try:
        done = await answer_queued_message(client, message["Body"], answer)
    finally:
        renewing.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await renewing
    if not done:
        return
    try:
        await asyncio.to_thread(
            sqs.delete_message, QueueUrl=queue_url, ReceiptHandle=receipt
        )
    except Exception:
        # It comes back once its hidden time runs out, and would be answered
        # twice; nothing more can be done about that from here.
        logger.exception("Could not take an answered message off the queue")


async def _keep_hidden(sqs: QueueClient, queue_url: str, receipt: str) -> None:
    """Renew a message's hidden time for as long as it is being answered."""
    while True:
        await asyncio.sleep(RENEW_EVERY_SECONDS)
        try:
            await asyncio.to_thread(
                sqs.change_message_visibility,
                QueueUrl=queue_url,
                ReceiptHandle=receipt,
                VisibilityTimeout=VISIBILITY_SECONDS,
            )
        except Exception:
            logger.exception("Could not keep a message hidden while it is answered")
