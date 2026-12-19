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
from footfault import Boundary, cases, raises
from slack_sdk.errors import SlackApiError
from slack_sdk.web.async_client import AsyncWebClient
from slack_sdk.web.async_slack_response import AsyncSlackResponse

from cobito import _queue
from cobito._queue import poll_queue
from cobito._queue_logic import ReceiveMessageResponse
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
    raises(lambda: RuntimeError("ServiceUnavailable")),
    raises(lambda: ConnectionError("endpoint unreachable")),
]
# How a Slack call fails: Slack answers with an error, the connection drops
# again after the SDK's one retry, or the call times out.
ANY_SLACK_CALL = [
    raises(
        lambda: SlackApiError(
            "internal_error", response({"ok": False, "error": "internal_error"})
        )
    ),
    raises(lambda: aiohttp.ServerDisconnectedError()),
    raises(lambda: TimeoutError()),
]
ANSWER_FAILURE = raises(lambda: RuntimeError("the agent failed"))


async def handed_over[T](
    call: Callable[..., T], /, *args: object, **kwargs: object
) -> T:
    # The loop runs on in the meantime, as it does while a thread works.
    await asyncio.sleep(0)
    return call(*args, **kwargs)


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

    def before() -> None:
        queue.__init__()
        slack.openings.clear()
        answers.prompts.clear()

    boundaries = [
        Boundary(
            queue,
            "receive_message",
            answer=queue.receive_message,
            failures=ANY_SQS_CALL,
        ),
        Boundary(
            queue,
            "change_message_visibility",
            answer=queue.change_message_visibility,
            failures=ANY_SQS_CALL,
        ),
        Boundary(
            queue, "delete_message", answer=queue.delete_message, failures=ANY_SQS_CALL
        ),
        Boundary(
            slack,
            "chat_postMessage",
            answer=slack.chat_postMessage,
            failures=ANY_SLACK_CALL,
        ),
        Boundary(answers, "answer", answer=answers.answer, failures=[ANSWER_FAILURE]),
    ]
    runs = cases(
        lambda: asyncio.run(poll()), boundaries, before=before, second_failures=True
    )
    happy = next(runs)
    outcome = happy.result
    assert isinstance(outcome, Outcome)
    assert sorted(outcome.deleted) == sorted(BODIES)
    assert sorted(outcome.openings) == sorted(prompt(r) for r in REQUESTS)
    assert sorted(outcome.answered) == sorted(prompt(r) for r in REQUESTS)
    assert outcome.tasks_left == 0
    assert any(
        call.boundary.name == "change_message_visibility" for call in happy.calls
    )

    checked = 0
    for case in runs:
        checked += 1
        outcome = case.result
        assert isinstance(outcome, Outcome), str(case)
        failed_calls = [c for c in (case.failed_call, case.then_call) if c]
        assert failed_calls, str(case)
        failed = {call.boundary.name for call in failed_calls}
        delete_failed = {
            str(call.kwargs["ReceiptHandle"])
            for call in failed_calls
            if call.boundary.name == "delete_message"
        }
        assert outcome.tasks_left == 0, str(case)
        # Nothing is answered twice, and nothing without its opening: each
        # request opened is handed to the answer once, failing or not.
        requests = [
            call.args[0] for call in case.calls if call.boundary.name == "answer"
        ]
        handed = [r.prompt for r in requests if isinstance(r, QueuedRequest)]
        assert len(handed) == len(requests), str(case)
        assert len(handed) == len(set(handed)), str(case)
        assert sorted(handed) == sorted(outcome.openings), str(case)
        assert "not a request" not in outcome.openings, str(case)
        for receipt in REQUESTS:
            opened = prompt(receipt) in outcome.openings
            deleted = receipt in outcome.deleted
            if opened:
                assert deleted or receipt in delete_failed, (str(case), receipt)
            else:
                # Only an opening that could not be posted leaves a request
                # to be delivered again.
                assert "chat_postMessage" in failed, (str(case), receipt)
                assert not deleted, (str(case), receipt)
        assert ("r-3" in outcome.deleted) != ("r-3" in delete_failed), str(case)
    assert checked >= len(happy.calls)
