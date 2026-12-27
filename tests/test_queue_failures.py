"""What answering a queue leaves when one call to SQS, Slack, or the answer fails.

`poll_queue` runs here as it runs for an app, against a fake queue that
hides what it hands out and remembers what is deleted, and a fake Slack
that remembers the openings posted. The queue holds two requests and a
body that is not one. Each run fails one of the calls, at every position
and in every way that call can fail, and, once more, each call that failure
brought about. It ends by cancelling the polling once every message was
taken up and its answer is done with.

Whatever fails, no request is answered twice. A request whose opening was
posted is answered and comes off the queue, even when the answer fails; one
whose opening could not be posted is left on the queue to be delivered
again, and is not answered. A body that is not a request comes off the
queue without a post. Only a failed delete leaves a message that was done
with on the queue, and cancelling leaves no task behind.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from typing import NamedTuple

import aiohttp
import pytest
from footfault import Failure, Patch, Result, check, run
from slack_sdk.errors import SlackApiError
from slack_sdk.web.async_client import AsyncWebClient
from slack_sdk.web.async_slack_response import AsyncSlackResponse

from cobito import _queue
from cobito._queue import answer_queued_message, poll_queue
from cobito._queue_logic import ReceiveMessageResponse
from cobito._requests import post_opening
from cobito._requests_logic import QueuedRequest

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

    def receive_message(self, **kwargs: str | int) -> ReceiveMessageResponse:
        count = int(kwargs["MaxNumberOfMessages"])
        taken, self.visible = self.visible[:count], self.visible[count:]
        self.received.extend(taken)
        if not taken:
            return {}
        return {
            "Messages": [
                {"Body": BODIES[receipt], "ReceiptHandle": receipt} for receipt in taken
            ]
        }

    def change_message_visibility(self, **_: str | int) -> object:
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
        # renewed.
        for _ in range(3):
            await asyncio.sleep(0)


def prompt(receipt: str) -> str:
    return json.loads(BODIES[receipt])["prompt"]


class Outcome(NamedTuple):
    """What the queue, Slack, and the answers were left with."""

    deleted: list[str]
    openings: list[str]
    answered: list[str]
    tasks_left: int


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


def delete_failed(result: Result[Outcome]) -> set[str]:
    return {
        str(call.kwargs["ReceiptHandle"])
        for call in result.failed_calls(to=FakeQueue.delete_message)
    }


def handed_to_the_answer(result: Result[Outcome]) -> list[object]:
    # The first argument is the instance.
    return [call.args[1] for call in result.calls(to=Answers.answer)]


def prompts_handed(result: Result[Outcome]) -> list[str]:
    return [
        r.prompt for r in handed_to_the_answer(result) if isinstance(r, QueuedRequest)
    ]


def opened(result: Result[Outcome], receipt: str) -> bool:
    return prompt(receipt) in result.return_value.openings


def cancelling_leaves_no_task_behind(result: Result[Outcome]) -> None:
    assert result.return_value.tasks_left == 0


# Nothing is answered twice, and nothing without its opening: each request
# opened is handed to the answer once, failing or not.
def only_requests_are_handed_to_the_answer(result: Result[Outcome]) -> None:
    assert len(prompts_handed(result)) == len(handed_to_the_answer(result))


def no_request_is_answered_twice(result: Result[Outcome]) -> None:
    handed = prompts_handed(result)
    assert len(handed) == len(set(handed))


def a_request_is_answered_just_when_its_opening_was_posted(
    result: Result[Outcome],
) -> None:
    assert sorted(prompts_handed(result)) == sorted(result.return_value.openings)


def a_body_that_is_not_a_request_gets_no_post(result: Result[Outcome]) -> None:
    assert "not a request" not in result.return_value.openings


def a_body_that_is_not_a_request_comes_off_the_queue_unless_its_delete_failed(
    result: Result[Outcome],
) -> None:
    assert ("r-3" in result.return_value.deleted) != ("r-3" in delete_failed(result))


def a_request_that_was_opened_comes_off_the_queue_unless_its_delete_failed(
    result: Result[Outcome],
) -> None:
    answered = [r for r in REQUESTS if opened(result, r)]
    if answered:
        for receipt in answered:
            assert receipt in result.return_value.deleted or receipt in delete_failed(
                result
            ), receipt


# Only an opening that could not be posted leaves a request to be delivered
# again.
def a_request_is_left_unopened_only_by_a_failed_post_and_stays_on_the_queue(
    result: Result[Outcome],
) -> None:
    unopened = [r for r in REQUESTS if not opened(result, r)]
    if unopened:
        for receipt in unopened:
            assert result.failed_calls(to=FakeSlack.chat_postMessage), receipt
            assert receipt not in result.return_value.deleted, receipt


def test_one_failed_call_answers_each_request_once_and_leaves_only_unopened_ones(
    monkeypatch: pytest.MonkeyPatch,
):
    # The calls are made in one order every run, so each run fails the call
    # the run with no failure made at the same position.
    monkeypatch.setattr(asyncio, "to_thread", handed_over)
    # No waiting between receives that fail, and the hidden time is renewed
    # as often as the loop comes round, so renewing is among the calls.
    monkeypatch.setattr(_queue, "receive_backoff_seconds", lambda _: 0)
    monkeypatch.setattr(_queue, "RENEW_EVERY_SECONDS", 0)
    queue = FakeQueue()
    slack = FakeSlack()
    answers = Answers()

    async def poll() -> Outcome:
        polling = asyncio.create_task(
            poll_queue(queue, QUEUE_URL, slack, answers.answer, max_in_flight=2)
        )
        here = asyncio.current_task()
        while len(queue.received) < len(BODIES) or len(asyncio.all_tasks()) > 2:
            # Polling goes on until cancelled; one that stopped is a failure
            # the outcome shows.
            if polling.done():
                break
            await asyncio.sleep(0)
        polling.cancel()
        await asyncio.gather(polling, return_exceptions=True)
        left = len(asyncio.all_tasks() - {here})
        return Outcome(queue.deleted, slack.openings, answers.prompts, left)

    patches = [
        Patch(FakeQueue.receive_message, failures=ANY_SQS_CALL),
        Patch(FakeQueue.change_message_visibility, failures=ANY_SQS_CALL),
        Patch(FakeQueue.delete_message, failures=ANY_SQS_CALL),
        Patch(FakeSlack.chat_postMessage, failures=ANY_SLACK_CALL),
        Patch(Answers.answer, failures=[ANSWER_FAILURE]),
    ]
    runs = run(poll, patches, reset=[queue, slack, answers])
    happy = next(runs)
    outcome = happy.return_value
    assert sorted(outcome.deleted) == sorted(BODIES)
    assert sorted(outcome.openings) == sorted(prompt(r) for r in REQUESTS)
    assert sorted(outcome.answered) == sorted(prompt(r) for r in REQUESTS)
    assert outcome.tasks_left == 0
    assert happy.calls(to=FakeQueue.change_message_visibility)

    check(
        runs,
        cancelling_leaves_no_task_behind,
        only_requests_are_handed_to_the_answer,
        no_request_is_answered_twice,
        a_request_is_answered_just_when_its_opening_was_posted,
        a_body_that_is_not_a_request_gets_no_post,
        a_body_that_is_not_a_request_comes_off_the_queue_unless_its_delete_failed,
        a_request_that_was_opened_comes_off_the_queue_unless_its_delete_failed,
        a_request_is_left_unopened_only_by_a_failed_post_and_stays_on_the_queue,
    )


IN_THREAD = "1700000000.000100"


@pytest.mark.parametrize("asked_in", [None, IN_THREAD])
def test_opening_an_answer_gives_its_thread_or_raises(asked_in: str | None):
    slack = FakeSlack()
    request = QueuedRequest(channel=CHANNEL, prompt="hi", thread_ts=asked_in)

    async def open_() -> str | Exception:
        try:
            return await post_opening(slack, request)
        except (SlackApiError, aiohttp.ClientError, TimeoutError) as error:
            return error

    runs = run(
        open_, [Patch(slack.chat_postMessage, failures=ANY_SLACK_CALL)], reset=[slack]
    )
    # An opening outside a thread starts one of its own.
    assert next(runs).return_value == (asked_in or "1700000001.000001")

    def an_opening_not_posted_raises_why(result: Result[str | Exception]) -> None:
        assert [result.return_value] == [f.effect for f in result.failures()]

    check(runs, an_opening_not_posted_raises_why)


def test_a_queued_message_is_delivered_again_only_when_its_opening_was_not_posted():
    slack = FakeSlack()
    answers = Answers()

    async def answer() -> bool:
        return await answer_queued_message(slack, BODIES["r-1"], answers.answer)

    runs = run(
        answer,
        [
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
