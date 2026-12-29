"""What answering a queue leaves when a call to SQS, Slack, or the answer fails.

The queue is a fake that hides what it hands out and remembers what is
deleted, and Slack a fake that remembers the openings posted. The queue
holds two requests and a body that is not one.

A request whose opening was posted is answered once and comes off the
queue, even when the answer fails; one whose opening could not be posted is
left on the queue to be delivered again, and is not answered. A body that
is not a request comes off the queue without a post.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable

import aiohttp
import pytest
from footfault import Failure, Patch, Result, check, run
from slack_sdk.errors import SlackApiError
from slack_sdk.web.async_client import AsyncWebClient
from slack_sdk.web.async_slack_response import AsyncSlackResponse

from cobito import _queue_service
from cobito._queue_logic import VISIBILITY_SECONDS, ReceiveMessageResponse
from cobito._queue_service import (
    _answer_and_settle,
    _keep_hidden,
    answer_queued_message,
    poll_queue,
)
from cobito._requests_logic import QueuedRequest
from cobito._requests_service import post_opening

QUEUE_URL = "https://sqs.us-east-1.amazonaws.com/123456789012/requests.fifo"
CHANNEL = "C0AAA0001"
BODIES = {
    "r-1": json.dumps({"channel": CHANNEL, "prompt": "Sum up today's sales."}),
    "r-2": json.dumps({"channel": CHANNEL, "prompt": "Who is on call?"}),
    "r-3": "not a request",
}
REQUESTS = ("r-1", "r-2")


def response(data: dict[str, object]) -> AsyncSlackResponse:
    return AsyncSlackResponse(
        client=None,
        http_verb="POST",
        api_url="https://slack.com/api/",
        req_args={},
        data=data,
        headers={},
        status_code=200,
    )


class FakeSlack(AsyncWebClient):
    """Slack as far as the openings posted."""

    def __init__(self) -> None:
        super().__init__()
        self.openings: list[str] = []

    async def chat_postMessage(self, **kwargs: object) -> AsyncSlackResponse:
        self.openings.append(str(kwargs.get("markdown_text")))
        return response({"ok": True, "ts": f"1700000001.{len(self.openings):06d}"})


class FakeQueue:
    """A queue that hides what it hands out and remembers what is deleted."""

    def __init__(self) -> None:
        self.visible = list(BODIES)
        self.received: list[str] = []
        self.deleted: list[str] = []
        self.renewed: list[tuple[str, int]] = []
        self.most_hidden = 0

    def receive_message(self, **kwargs: str | int) -> ReceiveMessageResponse:
        count = int(kwargs["MaxNumberOfMessages"])
        taken, self.visible = self.visible[:count], self.visible[count:]
        self.received.extend(taken)
        hidden = len(self.received) - len(self.deleted)
        self.most_hidden = max(self.most_hidden, hidden)
        if not taken:
            return {}
        return {
            "Messages": [
                {"Body": BODIES[receipt], "ReceiptHandle": receipt} for receipt in taken
            ]
        }

    def change_message_visibility(self, **kwargs: str | int) -> object:
        receipt = str(kwargs["ReceiptHandle"])
        self.renewed.append((receipt, int(kwargs["VisibilityTimeout"])))
        return {}

    def delete_message(self, **kwargs: str | int) -> object:
        self.deleted.append(str(kwargs["ReceiptHandle"]))
        return {}


class Answers:
    """The app's answers, as the prompts it was asked."""

    def __init__(self) -> None:
        self.prompts: list[str] = []

    async def answer(self, request: QueuedRequest, _thread_ts: str) -> None:
        self.prompts.append(request.prompt)
        # Answering takes a while, long enough for the hidden time to be
        # renewed more than once.
        for _ in range(8):
            await asyncio.sleep(0)


def prompt(receipt: str) -> str:
    return json.loads(BODIES[receipt])["prompt"]


# How an SQS call fails: AWS refuses it, or it cannot be reached.
ANY_SQS_CALL = [
    Failure(RuntimeError("ServiceUnavailable")),
    Failure(ConnectionError("endpoint unreachable")),
]
# How a Slack call fails: Slack answers with an error, the connection drops
# again after the SDK's one retry, or the call times out.
ANY_SLACK_CALL = [
    Failure(
        SlackApiError(
            "internal_error", response({"ok": False, "error": "internal_error"})
        )
    ),
    Failure(aiohttp.ServerDisconnectedError()),
    Failure(TimeoutError()),
]
ANSWER_FAILURE = Failure(RuntimeError("the agent failed"))


async def handed_over[T](
    call: Callable[..., T], /, *args: object, **kwargs: object
) -> T:
    # The loop runs on in the meantime, as it does while a thread works.
    await asyncio.sleep(0)
    return call(*args, **kwargs)


def at_once(monkeypatch: pytest.MonkeyPatch) -> None:
    """Nothing waits, so the hidden time is renewed as the loop comes round."""
    monkeypatch.setattr(asyncio, "to_thread", handed_over)
    monkeypatch.setattr(_queue_service, "receive_backoff_seconds", lambda _: 0)
    monkeypatch.setattr(_queue_service, "RENEW_EVERY_SECONDS", 0)


@pytest.mark.parametrize("room", [1, 2, 10])
def test_polling_answers_every_message_whatever_receive_fails_until_cancelled(
    room: int, monkeypatch: pytest.MonkeyPatch
):
    at_once(monkeypatch)
    queue = FakeQueue()
    slack = FakeSlack()
    answers = Answers()

    async def poll() -> int:
        """Poll until each message is done with; the tasks left once cancelled."""
        polling = asyncio.create_task(
            poll_queue(queue, QUEUE_URL, slack, answers.answer, max_in_flight=room)
        )
        while not polling.done() and len(queue.deleted) < len(BODIES):
            await asyncio.sleep(0)
        polling.cancel()
        await asyncio.gather(polling, return_exceptions=True)
        return len(asyncio.all_tasks() - {asyncio.current_task()})

    def every_message_is_answered_and_comes_off_once(result: Result[int]) -> None:
        assert sorted(answers.prompts) == sorted(prompt(r) for r in REQUESTS)
        assert sorted(queue.deleted) == sorted(BODIES)

    def no_more_are_taken_than_there_is_room_for(result: Result[int]) -> None:
        assert queue.most_hidden <= room

    def cancelling_leaves_no_task_behind(result: Result[int]) -> None:
        assert result.return_value == 0

    check(
        run(
            poll,
            [Patch(queue.receive_message, failures=ANY_SQS_CALL)],
            reset=[queue, slack, answers],
        ),
        every_message_is_answered_and_comes_off_once,
        no_more_are_taken_than_there_is_room_for,
        cancelling_leaves_no_task_behind,
    )


def test_cancelling_the_polling_stops_the_answers_under_way(
    monkeypatch: pytest.MonkeyPatch,
):
    at_once(monkeypatch)
    queue = FakeQueue()
    stopped: list[str] = []

    async def never_done(request: QueuedRequest, _thread_ts: str) -> None:
        try:
            await asyncio.Event().wait()
        finally:
            stopped.append(request.prompt)

    async def poll() -> None:
        polling = asyncio.create_task(
            poll_queue(queue, QUEUE_URL, FakeSlack(), never_done)
        )
        while "r-3" not in queue.deleted:
            await asyncio.sleep(0)
        assert not stopped
        polling.cancel()
        await asyncio.gather(polling, return_exceptions=True)
        for _ in range(5):
            await asyncio.sleep(0)
        assert sorted(stopped) == sorted(prompt(r) for r in REQUESTS)

    asyncio.run(poll())
    # They are delivered again.
    assert queue.deleted == ["r-3"]


def test_a_message_settled_comes_off_the_queue_unless_it_is_to_come_again(
    monkeypatch: pytest.MonkeyPatch,
):
    at_once(monkeypatch)
    queue = FakeQueue()
    slack = FakeSlack()
    answers = Answers()
    message = {"Body": BODIES["r-1"], "ReceiptHandle": "r-1"}
    runs = run(
        _answer_and_settle,
        args=lambda: [queue, QUEUE_URL, slack, answers.answer, message],
        patches=[
            Patch(queue.change_message_visibility, failures=ANY_SQS_CALL),
            Patch(queue.delete_message, failures=ANY_SQS_CALL),
            Patch(slack.chat_postMessage, failures=ANY_SLACK_CALL),
            Patch(answers.answer, failures=[ANSWER_FAILURE]),
        ],
        reset=[queue, slack, answers],
    )
    happy = next(runs)
    assert queue.deleted == ["r-1"]
    # Kept hidden while it is answered, over and over.
    assert len(happy.calls(to=queue.change_message_visibility)) > 1

    def nothing_is_raised(result: Result[None]) -> None:
        assert result.raised is None

    def it_comes_off_just_when_it_was_opened_and_the_delete_went_through(
        result: Result[None],
    ) -> None:
        deletes = result.failed_calls(to=queue.delete_message)
        assert bool(queue.deleted) == (bool(slack.openings) and not deletes)

    def it_is_not_kept_hidden_once_it_is_settled(result: Result[None]) -> None:
        done = [call.function for call in result.calls()]
        if queue.delete_message in done:
            after = done[done.index(queue.delete_message) :]
            assert queue.change_message_visibility not in after

    check(
        runs,
        nothing_is_raised,
        it_comes_off_just_when_it_was_opened_and_the_delete_went_through,
        it_is_not_kept_hidden_once_it_is_settled,
    )


def test_a_message_is_kept_hidden_whatever_renewal_fails_until_cancelled(
    monkeypatch: pytest.MonkeyPatch,
):
    at_once(monkeypatch)
    queue = FakeQueue()

    async def keep() -> bool:
        """Keep a message hidden for three renewals; whether it then stopped."""
        keeping = asyncio.create_task(_keep_hidden(queue, QUEUE_URL, "r-1"))
        while not keeping.done() and len(queue.renewed) < 3:
            await asyncio.sleep(0)
        keeping.cancel()
        await asyncio.gather(keeping, return_exceptions=True)
        return keeping.cancelled()

    def it_goes_on_being_renewed_until_it_is_cancelled(result: Result[bool]) -> None:
        assert queue.renewed == [("r-1", VISIBILITY_SECONDS)] * 3
        assert result.return_value

    check(
        run(
            keep,
            [Patch(queue.change_message_visibility, failures=ANY_SQS_CALL)],
            reset=[queue],
        ),
        it_goes_on_being_renewed_until_it_is_cancelled,
    )


IN_THREAD = "1700000000.000100"


@pytest.mark.parametrize("asked_in", [None, IN_THREAD])
def test_opening_an_answer_gives_its_thread_or_raises(asked_in: str | None):
    slack = FakeSlack()
    request = QueuedRequest(channel=CHANNEL, prompt="hi", thread_ts=asked_in)
    runs = run(
        post_opening,
        args=[slack, request],
        patches=[Patch(slack.chat_postMessage, failures=ANY_SLACK_CALL)],
        reset=[slack],
    )
    # An opening outside a thread starts one of its own.
    assert next(runs).return_value == (asked_in or "1700000001.000001")

    def an_opening_not_posted_raises_why(result: Result[str]) -> None:
        assert [result.raised] == [f.effect for f in result.failures()]

    check(runs, an_opening_not_posted_raises_why)


def test_a_queued_message_is_delivered_again_only_when_its_opening_was_not_posted():
    slack = FakeSlack()
    answers = Answers()
    runs = run(
        answer_queued_message,
        args=lambda: [slack, BODIES["r-1"], answers.answer],
        patches=[
            Patch(slack.chat_postMessage, failures=ANY_SLACK_CALL),
            Patch(answers.answer, failures=[ANSWER_FAILURE]),
        ],
        reset=[slack, answers],
    )
    assert next(runs).return_value is True
    assert answers.prompts == [prompt("r-1")]

    def it_is_done_with_just_when_its_opening_was_posted(result: Result[bool]) -> None:
        assert result.return_value == bool(slack.openings)

    def it_is_answered_just_when_its_opening_was_posted(result: Result[bool]) -> None:
        assert len(result.calls(to=answers.answer)) == len(slack.openings)

    check(
        runs,
        it_is_done_with_just_when_its_opening_was_posted,
        it_is_answered_just_when_its_opening_was_posted,
    )
