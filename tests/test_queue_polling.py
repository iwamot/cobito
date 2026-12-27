"""How `poll_queue` takes requests up while nothing fails but receiving.

The queue and Slack are the fakes of `test_queue_failures`.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable

import pytest
from test_queue_failures import CHANNEL, QUEUE_URL, FakeQueue, FakeSlack

from cobito import _queue
from cobito._queue import Answer, answer_queued_message, poll_queue
from cobito._queue_logic import ReceiveMessageResponse
from cobito._requests_logic import QueuedRequest


async def poll_until(
    done: Callable[[], bool], queue: FakeQueue, answer: Answer, max_in_flight: int
) -> None:
    """Poll the queue until something holds, then cancel."""
    polling = asyncio.create_task(
        poll_queue(queue, QUEUE_URL, FakeSlack(), answer, max_in_flight=max_in_flight)
    )
    while not done() and not polling.done():
        await asyncio.sleep(0)
    polling.cancel()
    await asyncio.gather(polling, return_exceptions=True)


@pytest.mark.parametrize("max_in_flight", [1, 2, 3])
def test_as_many_requests_are_answered_at_once_as_allowed(max_in_flight: int):
    queue = FakeQueue()
    queue.visible = ["r-1", "r-2"] * 4
    running = 0
    at_once: list[int] = []

    async def answer(_request: QueuedRequest, _thread_ts: str) -> None:
        nonlocal running
        running += 1
        at_once.append(running)
        # Long enough for the queue to be asked for more.
        await asyncio.sleep(0.02)
        running -= 1

    asyncio.run(
        poll_until(lambda: len(queue.deleted) == 8, queue, answer, max_in_flight)
    )

    assert len(at_once) == 8
    assert max(at_once) == max_in_flight


def test_cancelling_stops_an_answer_under_way_and_leaves_its_message():
    queue = FakeQueue()
    queue.visible = ["r-1"]
    began: list[str] = []
    ended: list[str] = []

    async def answer(request: QueuedRequest, _thread_ts: str) -> None:
        began.append(request.prompt)
        try:
            await asyncio.Event().wait()
        finally:
            ended.append(request.prompt)

    async def poll() -> int:
        await poll_until(lambda: bool(began), queue, answer, 2)
        # The answers are cancelled, and end as the loop comes round.
        for _ in range(5):
            await asyncio.sleep(0)
        return len(asyncio.all_tasks())

    assert asyncio.run(poll()) == 1
    assert ended == began
    assert queue.deleted == []


def test_the_wait_grows_with_receives_failing_in_a_row(monkeypatch: pytest.MonkeyPatch):
    in_a_row: list[int] = []

    def wait(failures: int) -> int:
        in_a_row.append(failures)
        return 0

    monkeypatch.setattr(_queue, "receive_backoff_seconds", wait)

    class Failing(FakeQueue):
        outcomes = iter([False, False, False, True, False, False])
        asked = 0

        def receive_message(self, **kwargs: str | int) -> ReceiveMessageResponse:
            self.asked += 1
            if not next(self.outcomes, True):
                raise ConnectionError("endpoint unreachable")
            return super().receive_message(**kwargs)

    queue = Failing()
    queue.visible = []

    async def answer(_request: QueuedRequest, _thread_ts: str) -> None:
        raise AssertionError("nothing was asked")

    asyncio.run(poll_until(lambda: queue.asked > 6, queue, answer, 2))

    assert in_a_row == [1, 2, 3, 1, 2]


@pytest.mark.parametrize(
    ("asked_in", "answered_in"),
    [
        ("1700000000.000100", "1700000000.000100"),
        # The opening post starts a thread of its own.
        (None, "1700000001.000001"),
    ],
)
def test_a_request_is_answered_in_its_thread_or_under_its_opening(
    asked_in: str | None, answered_in: str
):
    threads: list[str] = []

    async def answer(_request: QueuedRequest, thread_ts: str) -> None:
        threads.append(thread_ts)

    thread = "null" if asked_in is None else f'"{asked_in}"'
    body = f'{{"channel": "{CHANNEL}", "prompt": "hi", "thread_ts": {thread}}}'

    assert asyncio.run(answer_queued_message(FakeSlack(), body, answer))
    assert threads == [answered_in]
