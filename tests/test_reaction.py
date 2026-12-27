"""The waiting reaction is taken off once, and only when it may be there."""

from __future__ import annotations

import asyncio

import aiohttp
import pytest
from slack_sdk.web.async_slack_response import AsyncSlackResponse
from test_reply_failures import CHANNEL, THREAD, FakeSlack, slack_error

from cobito import WaitingReaction


@pytest.mark.parametrize(
    ("failure", "removals"),
    [
        (None, 1),
        # Slack said it is not there.
        (slack_error("missing_scope"), 0),
        # It may be there all the same.
        (aiohttp.ServerDisconnectedError(), 1),
        (TimeoutError(), 1),
    ],
)
def test_the_reaction_is_taken_off_once_unless_slack_refused_it(
    failure: Exception | None, removals: int
):
    class Slack(FakeSlack):
        removed = 0

        async def reactions_add(self, **kwargs: object) -> AsyncSlackResponse:
            if failure is not None:
                raise failure
            return await super().reactions_add(**kwargs)

        async def reactions_remove(self, **kwargs: object) -> AsyncSlackResponse:
            self.removed += 1
            return await super().reactions_remove(**kwargs)

    slack = Slack()

    async def wait() -> None:
        waiting = WaitingReaction(slack, channel_id=CHANNEL, message_ts=THREAD)
        await waiting.clear()
        assert slack.removed == 0
        await waiting.add()
        await waiting.clear()
        await waiting.clear()

    asyncio.run(wait())

    assert slack.removed == removals
