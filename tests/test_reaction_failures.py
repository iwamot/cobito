"""What the waiting reaction leaves on a post when putting it on or off fails.

Slack is the fake of `test_reply_failures`. The reaction is only a marker,
so neither call ever raises.
"""

from __future__ import annotations

from footfault import Failure, Patch, Result, check, run
from test_reply_failures import ANY_CALL, CHANNEL, SLACK_ERROR, THREAD, FakeSlack

from cobito import WaitingReaction


def test_adding_the_reaction_never_fails_the_reply():
    slack = FakeSlack()

    async def add() -> None:
        await WaitingReaction(slack, channel_id=CHANNEL, message_ts=THREAD).add()

    runs = run(add, [Patch(slack.reactions_add, failures=ANY_CALL)], reset=[slack])
    next(runs)
    assert slack.reacted

    def it_does_not_raise_and_shows_nothing(result: Result[None]) -> None:
        assert result.return_value is None
        assert not slack.reacted

    check(runs, it_does_not_raise_and_shows_nothing)


def test_clearing_takes_off_once_a_reaction_that_may_be_on():
    slack = FakeSlack()

    async def clear() -> None:
        reaction = WaitingReaction(slack, channel_id=CHANNEL, message_ts=THREAD)
        await reaction.add()
        await reaction.clear()
        await reaction.clear()

    def put_on_unanswered(**_: object) -> None:
        slack.reacted = True
        raise TimeoutError

    runs = run(
        clear,
        [
            # How putting it on ended: refused, or with no answer.
            Patch(
                slack.reactions_add, failures=[SLACK_ERROR, Failure(put_on_unanswered)]
            ),
            Patch(slack.reactions_remove, failures=ANY_CALL),
        ],
        reset=[slack],
    )
    next(runs)
    assert not slack.reacted

    def it_is_tried_once_unless_slack_refused_to_put_it_on(
        result: Result[None],
    ) -> None:
        refused = SLACK_ERROR in result.failures(to=slack.reactions_add)
        assert len(result.calls(to=slack.reactions_remove)) == (0 if refused else 1)

    def it_stays_only_when_taking_it_off_failed(result: Result[None]) -> None:
        assert slack.reacted == bool(result.failed_calls(to=slack.reactions_remove))

    check(
        runs,
        it_is_tried_once_unless_slack_refused_to_put_it_on,
        it_stays_only_when_taking_it_off_failed,
    )
