"""A long reply is spread over messages with nothing lost, added or cut apart.

Slack is the fake of `test_reply_failures`, given Slack's limit on how long
one message can be. A code block a message ends inside is opened again in
the next one.
"""

from __future__ import annotations

import asyncio
from itertools import pairwise, product

from slack_sdk.web.async_slack_response import AsyncSlackResponse
from test_reply_failures import (
    CHANNEL,
    THREAD,
    FakeSlack,
    markdown,
    slack_error,
)

from cobito import ReplyRenderer, RotatingChatStream, TextDelta
from cobito._stream_logic import open_fence

LIMIT = 12_000

REPLIES: dict[str, str] = {
    "paragraphs": "A few words.\n\n" * 2_500,
    # Nowhere to move on, so Slack's limit cuts it.
    "one paragraph": "word " * 6_000,
    "one code block": "Here:\n\n```python\n"
    + "x = 1\n" * 5_000
    + "```\n\nThat is all.",
    "one line of code": "```\n" + "x" * 30_000 + "\n```\n",
    "code between paragraphs": ("Some words.\n\n```sh\nls\n\npwd\n```\n\n" * 900),
}


class LimitedSlack(FakeSlack):
    """Slack refusing what would make a message longer than its limit."""

    async def chat_appendStream(self, **kwargs: object) -> AsyncSlackResponse:
        self._check(kwargs)
        return await super().chat_appendStream(**kwargs)

    async def chat_stopStream(self, **kwargs: object) -> AsyncSlackResponse:
        self._check(kwargs)
        return await super().chat_stopStream(**kwargs)

    def _check(self, kwargs: dict[str, object]) -> None:
        sent = self.streams[str(kwargs["ts"])]
        if len(sent) + len(markdown(kwargs.get("chunks"))) > LIMIT:
            raise slack_error("msg_too_long")


async def stream(slack: FakeSlack, deltas: list[str], buffer_size: int) -> None:
    renderer = ReplyRenderer(
        RotatingChatStream(
            slack,
            channel=CHANNEL,
            thread_ts=THREAD,
            recipient_team_id="T0AAA0001",
            recipient_user_id="U0AAA0001",
            buffer_size=buffer_size,
        )
    )
    for delta in deltas:
        await renderer.handle(TextDelta(delta))
    await renderer.finish()


def rejoined(messages: list[str]) -> str:
    """The reply the messages read as, without the code blocks opened again."""
    whole = messages[0]
    for before, message in pairwise(messages):
        fence = open_fence(before)
        if fence is not None:
            assert message.startswith(fence + "\n")
            message = message.removeprefix(fence + "\n")
        whole += message
    return whole


def test_a_long_reply_is_whole_across_its_messages():
    for name, size, buffer_size in product(REPLIES, [97, 5_000], [1, 256]):
        reply = REPLIES[name]
        slack = LimitedSlack()

        deltas = [reply[i : i + size] for i in range(0, len(reply), size)]
        asyncio.run(stream(slack, deltas, buffer_size))

        messages = list(slack.streams.values())
        assert rejoined(messages) == reply, (name, size, buffer_size)
        assert len(messages) > 2
        assert not slack.open


def test_a_paragraph_that_fits_is_not_cut():
    for size, buffer_size in product([97, 5_000, 40_000], [1, 256]):
        reply = REPLIES["paragraphs"]
        slack = LimitedSlack()

        deltas = [reply[i : i + size] for i in range(0, len(reply), size)]
        asyncio.run(stream(slack, deltas, buffer_size))

        messages = list(slack.streams.values())
        assert "".join(messages) == reply
        assert all(message.endswith("\n\n") for message in messages), size
