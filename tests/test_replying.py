from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator

import pytest

from cobito._replying import Arrival, send_with_resend
from cobito._resend import history_cut_metadata

BOT = "UBOT00001"
EVENT = "app_history"


def _thread(exchanges: int) -> list[dict]:
    replies = []
    for i in range(exchanges):
        replies.append({"ts": f"{i}.1", "user": "U0AAA", "text": f"q{i}"})
        replies.append({"ts": f"{i}.2", "user": BOT, "text": f"a{i}"})
    return replies


class _Failure(Exception):
    pass


async def _events(items: list[object]) -> AsyncIterator[object]:
    for item in items:
        yield item


def _sender(outcomes: list[tuple[list[object], bool]]):
    """A `send` that streams the given events and then fails or succeeds.

    Each try takes the next outcome: the events it streams through the
    arrival, and whether it then fails.
    """
    calls: list[tuple[list[str], dict | None]] = []

    async def send(sent: list[dict], metadata: dict | None, arrival: Arrival) -> None:
        events, fails = outcomes[len(calls)]
        calls.append(([r["ts"] for r in sent], metadata))
        async for _ in arrival.watch(_events(events)):
            pass
        if fails:
            raise _Failure

    return send, calls


def _run(send, replies: list[dict], **kwargs) -> None:
    asyncio.run(
        send_with_resend(replies, send, bot_user_id=BOT, event_type=EVENT, **kwargs)
    )


def test_a_reply_that_succeeds_is_sent_once_uncut():
    replies = _thread(3)
    send, calls = _sender([(["hi"], False)])

    _run(send, replies)

    assert calls == [([r["ts"] for r in replies], None)]


def test_a_failure_before_anything_arrived_is_resent_unchanged_first():
    replies = _thread(3)
    send, calls = _sender([([], True), (["hi"], False)])

    _run(send, replies)

    everything = [r["ts"] for r in replies]
    assert calls == [(everything, None), (everything, None)]


def test_then_the_oldest_replies_go_and_the_cut_is_recorded():
    replies = _thread(11)
    send, calls = _sender([([], True), ([], True), (["hi"], False)])

    _run(send, replies)

    sent, metadata = calls[2]
    # The first dropping try drops the oldest reply and the answer to it.
    assert sent == [r["ts"] for r in replies[2:]]
    assert metadata == history_cut_metadata("1.1", event_type=EVENT)


def test_the_tries_end_with_the_last_failure_once_nothing_is_left_to_drop():
    replies = _thread(1)[:1]
    send, calls = _sender([([], True), ([], True)])

    with pytest.raises(_Failure):
        _run(send, replies)

    assert len(calls) == 2


def test_a_failure_after_something_arrived_is_not_resent():
    send, calls = _sender([(["started"], True)])

    with pytest.raises(_Failure):
        _run(send, _thread(3))

    assert len(calls) == 1


def test_a_failure_that_is_not_resendable_is_not_resent():
    send, calls = _sender([([], True)])

    with pytest.raises(_Failure):
        _run(send, _thread(3), resendable=lambda error: not isinstance(error, _Failure))

    assert len(calls) == 1


def test_an_event_that_does_not_count_leaves_the_failure_resendable():
    send, calls = _sender([(["error event"], True), (["hi"], False)])

    _run(send, _thread(3), counts=lambda event: event != "error event")

    assert len(calls) == 2


def test_arrival_passes_every_event_through():
    async def collect() -> tuple[list[object], bool]:
        arrival = Arrival(lambda event: event == 2)
        seen = [event async for event in arrival.watch(_events([1, 2, 3]))]
        return seen, arrival.arrived

    assert asyncio.run(collect()) == ([1, 2, 3], True)


def test_arrival_with_nothing_counted_stays_unarrived():
    async def collect() -> bool:
        arrival = Arrival(lambda _: False)
        async for _ in arrival.watch(_events([1, 2])):
            pass
        return arrival.arrived

    assert asyncio.run(collect()) is False


def test_each_resend_is_logged_with_the_suffix(caplog):
    send, _ = _sender([([], True), ([], True), (["hi"], False)])

    with caplog.at_level("WARNING", logger="cobito"):
        _run(send, _thread(11), log_suffix=" (session: s-1)")

    resending = "The reply failed before anything arrived; resending"
    assert [r.getMessage() for r in caplog.records] == [
        f"{resending} 22 of 22 replies (session: s-1)",
        f"{resending} 20 of 22 replies (session: s-1)",
    ]
