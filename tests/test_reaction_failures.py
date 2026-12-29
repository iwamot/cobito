"""What the waiting reaction leaves on a post when putting it on or off fails.

Slack is the fake of `test_reply_failures`. The reaction is only a marker,
so neither call ever raises.
"""

from __future__ import annotations

import asyncio

from footfault import Failure, Patch, Result, check, run
from test_reply_failures import (
    ANY_CALL,
    CHANNEL,
    SLACK_ERROR,
    THREAD,
    FakeSlack,
    slack_error,
)

from cobito import WaitingReaction


def test_adding_the_reaction_never_fails_the_reply():
    slack = FakeSlack()
    reaction = WaitingReaction(slack, channel_id=CHANNEL, message_ts=THREAD)

    def put_on_unanswered(**_: object) -> None:
        slack.reacted = True
        raise TimeoutError

    # The SDK sends the call again after losing the connection, and the
    # first may have put it on.
    already_on = Failure(slack_error("already_reacted"))
    failures = [*ANY_CALL, Failure(put_on_unanswered), already_on]
    runs = run(
        reaction.add,
        [Patch(slack.reactions_add, failures=failures)],
        reset=[slack, reaction],
    )
    next(runs)
    assert slack.reacted

    def it_does_not_raise(result: Result[None]) -> None:
        assert result.raised is None

    def clearing_takes_off_what_may_be_on_and_nothing_slack_refused(
        result: Result[None],
    ) -> None:
        slack.reacted = True
        asyncio.run(reaction.clear())
        assert slack.reacted == (SLACK_ERROR in result.failures())

    check(
        runs,
        it_does_not_raise,
        clearing_takes_off_what_may_be_on_and_nothing_slack_refused,
    )


def test_clearing_takes_the_reaction_off_and_is_tried_once():
    slack = FakeSlack()
    reaction = WaitingReaction(slack, channel_id=CHANNEL, message_ts=THREAD)
    asyncio.run(reaction.add())

    runs = run(
        reaction.clear,
        [Patch(slack.reactions_remove, failures=ANY_CALL)],
        reset=[slack, reaction],
    )
    next(runs)
    assert not slack.reacted

    def it_does_not_raise(result: Result[None]) -> None:
        assert result.raised is None

    def it_stays_when_taking_it_off_failed_however_often_it_is_cleared(
        result: Result[None],
    ) -> None:
        asyncio.run(reaction.clear())
        assert slack.reacted

    check(
        runs,
        it_does_not_raise,
        it_stays_when_taking_it_off_failed_however_often_it_is_cleared,
    )
