"""What is sent when sending a conversation fails, and what is told of it.

The agent streams one event, unless the conversation is longer than its model
takes. Each run fails one of the tries, or all of
them: before anything arrived, after the reply started, or in a way no
shorter conversation avoids.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from itertools import pairwise
from typing import Self

import pytest
from footfault import Call, Failure, Patch, Result, check, run

from cobito import Arrival, history_cut_metadata, send_with_resend

BOT = "UBOT00001"
EVENT = "app_history"
REPLIES = [
    {"ts": f"{turn}.{n}", "user": user, "text": "words"}
    for turn in range(1, 12)
    for n, user in ((1, "U0AAA0001"), (2, BOT))
]


class Refused(Exception):
    """A failure another try, or a shorter conversation, may avoid."""


class TimedOut(Exception):
    """A failure that no shorter conversation avoids."""


async def events(*items: str) -> AsyncIterator[str]:
    for item in items:
        yield item


class Agent:
    """An agent whose model takes only so many replies."""

    def __init__(self, takes: int) -> None:
        self.takes = takes

    async def send(
        self, sent: list[dict], _metadata: dict | None, arrival: Arrival
    ) -> None:
        if len(sent) > self.takes:
            raise Refused
        async for _ in arrival.watch(events("hello")):
            pass


async def tell_and_fail(_sent: list[dict], _metadata: object, arrival: Arrival) -> None:
    """The stream tells of the failure itself, which starts no reply."""
    async for _ in arrival.watch(events("error")):
        pass
    raise Refused


async def start_and_fail(
    _sent: list[dict], _metadata: object, arrival: Arrival
) -> None:
    async for _ in arrival.watch(events("hel")):
        pass
    raise Refused


BEFORE = [Failure(Refused), Failure(tell_and_fail)]
FINAL = [Failure(start_and_fail), Failure(TimedOut)]


@pytest.mark.parametrize("takes", [len(REPLIES), 5])
def test_a_conversation_is_sent_again_and_then_shorter_until_a_reply_starts(takes: int):
    agent = Agent(takes)

    def sent(result: Result[None]) -> list[list[dict]]:
        tries = []
        for call in result.calls(to=agent.send):
            replies = call.args[0]
            assert isinstance(replies, list)
            tries.append(replies)
        return tries

    def failed(call: Call) -> bool:
        replies = call.args[0]
        assert isinstance(replies, list)
        return call.failure is not None or len(replies) > takes

    def it_raises_just_when_the_last_try_failed(
        result: Result[None],
    ) -> None:
        last_failed = failed(result.calls(to=agent.send)[-1])
        assert (result.raised is not None) == last_failed

    def only_the_last_try_may_have_started_a_reply_or_timed_out(
        result: Result[None],
    ) -> None:
        assert all(
            call.failure not in FINAL for call in result.calls(to=agent.send)[:-1]
        )

    def the_first_two_tries_are_whole_and_each_later_one_is_a_shorter_end(
        result: Result[None],
    ) -> None:
        tries = sent(result)
        assert all(replies == REPLIES for replies in tries[:2])
        for before, after in pairwise(tries[1:]):
            assert 0 < len(after) < len(before)
            assert after == REPLIES[-len(after) :]

    def a_failure_that_may_pass_is_given_up_only_with_nothing_left_to_drop(
        result: Result[None],
    ) -> None:
        last = result.calls(to=agent.send)[-1]
        if failed(last) and last.failure not in FINAL:
            # The newest thing a person said, and what the bot said to it.
            assert sent(result)[-1] == REPLIES[-2:]

    def a_shortened_try_records_where_it_was_cut(
        result: Result[None],
    ) -> None:
        for n, call in enumerate(result.calls(to=agent.send)):
            replies = sent(result)[n]
            assert call.args[1] == (
                None
                if n < 2
                else history_cut_metadata(replies[0]["ts"], event_type=EVENT)
            )

    check(
        run(
            send_with_resend,
            args=lambda: [REPLIES, agent.send],
            kwargs={
                "bot_user_id": BOT,
                "event_type": EVENT,
                "resendable": lambda error: not isinstance(error, TimedOut),
                "counts": lambda event: event != "error",
            },
            patches=[Patch(agent.send, failures=[*BEFORE, *FINAL])],
        ),
        it_raises_just_when_the_last_try_failed,
        only_the_last_try_may_have_started_a_reply_or_timed_out,
        the_first_two_tries_are_whole_and_each_later_one_is_a_shorter_end,
        # A model that takes everything does once the failure has passed.
        *(
            [a_failure_that_may_pass_is_given_up_only_with_nothing_left_to_drop]
            if takes < len(REPLIES)
            else []
        ),
        a_shortened_try_records_where_it_was_cut,
    )


class Stream:
    """A reply's events, which can stop coming at any of them."""

    def __init__(self) -> None:
        self.left = list(STREAMED)

    def __aiter__(self) -> Self:
        return self

    async def __anext__(self) -> str:
        if not self.left:
            raise StopAsyncIteration
        return self.left.pop(0)


STREAMED = ["error", "hel", "lo"]


def test_watching_a_stream_passes_on_each_event_and_notes_what_counts():
    arrival = Arrival(lambda event: event != "error")
    runs = run(
        arrival.watch,
        args=lambda: [Stream()],
        patches=[Patch(Stream.__anext__, failures=[Failure(ConnectionError)])],
        reset=[arrival],
    )
    assert next(runs).return_value == STREAMED
    assert arrival.arrived

    def the_failure_is_passed_on_after_the_events_before_it(
        result: Result[list[str]],
    ) -> None:
        assert isinstance(result.raised, ConnectionError)
        assert result.return_value == STREAMED[: len(result.calls()) - 1]

    def the_reply_has_arrived_once_an_event_that_counts_did(
        result: Result[list[str]],
    ) -> None:
        assert arrival.arrived == (len(result.return_value) > 1)

    check(
        runs,
        the_failure_is_passed_on_after_the_events_before_it,
        the_reply_has_arrived_once_an_event_that_counts_did,
    )
