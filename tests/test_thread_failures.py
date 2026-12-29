"""What is taken of a thread when reading it from Slack fails.

A thread that cannot be read is an error: the post must not be answered as
if it stood alone, nor passed over as if it were not for the bot.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable

import pytest
from footfault import Patch, Result, check, run
from slack_sdk.web.async_client import AsyncWebClient
from slack_sdk.web.async_slack_response import AsyncSlackResponse
from test_reply_failures import ANY_CALL, CHANNEL, THREAD, response

from cobito import ParentMentions, get_replies, is_addressed_to_bot
from cobito._threads_service import _is_bots_thread

BOT = "UBOT00001"
PERSON = "U0AAA0001"
IN_THREAD = {"user": PERSON, "ts": "1700000009.000100", "thread_ts": THREAD}


class Threads(AsyncWebClient):
    """Slack holding one thread, whose parent the test chooses."""

    def __init__(self, parent: dict) -> None:
        super().__init__()
        self.parent = parent

    async def conversations_replies(self, **kwargs: object) -> AsyncSlackResponse:
        assert (kwargs["channel"], kwargs["ts"]) == (CHANNEL, THREAD)
        reply = {"ts": "1700000005.000100", "text": "a reply"}
        if kwargs.get("include_all_metadata"):
            reply["metadata"] = {"event_type": "cut", "event_payload": {}}
        return response({"ok": True, "messages": [self.parent, reply]})

    async def conversations_history(self, **kwargs: object) -> AsyncSlackResponse:
        assert (kwargs["channel"], kwargs["latest"]) == (CHANNEL, THREAD)
        # Slack leaves out the post at `latest` unless asked for it.
        messages = [self.parent] if kwargs.get("inclusive") else []
        return response({"ok": True, "messages": messages})


def test_getting_replies_gives_the_whole_thread_or_raises():
    parent = {"ts": THREAD, "user": PERSON, "text": "a question"}
    slack = Threads(parent)
    runs = run(
        get_replies,
        args=[slack, IN_THREAD],
        kwargs={"channel_id": CHANNEL, "user_id": PERSON},
        patches=[Patch(slack.conversations_replies, failures=ANY_CALL)],
    )
    replies = next(runs).return_value
    assert replies[0] == parent
    assert "metadata" in replies[1]

    def a_thread_not_read_raises_why(result: Result[list[dict]]) -> None:
        assert [result.raised] == [f.effect for f in result.failures()]

    check(runs, a_thread_not_read_raises_why)


@pytest.mark.parametrize("tell", [is_addressed_to_bot, _is_bots_thread])
@pytest.mark.parametrize(
    ("parent", "bots"),
    [
        ({"user": PERSON, "text": f"<@{BOT}> hello"}, True),
        ({"user": BOT, "text": "good morning"}, True),
        ({"user": PERSON, "text": "hello"}, False),
    ],
    ids=["mentions the bot", "made by the bot", "neither"],
)
def test_whether_a_post_is_for_the_bot_is_remembered_only_once_the_thread_was_read(
    parent: dict, bots: bool, tell: Callable[..., Awaitable[bool]]
):
    slack = Threads({"ts": THREAD, **parent})
    mentions = ParentMentions()

    asked = {
        "channel_id": CHANNEL,
        "bot_user_id": BOT,
        "parent_mentions": mentions,
    }
    runs = run(
        tell,
        args=[slack, IN_THREAD],
        kwargs=asked,
        patches=[Patch(slack.conversations_history, failures=ANY_CALL)],
        reset=[mentions],
    )
    assert next(runs).return_value is bots
    assert mentions.get(CHANNEL, THREAD) is bots

    def a_thread_not_read_raises_why_and_is_not_remembered(
        result: Result[bool],
    ) -> None:
        assert [result.raised] == [f.effect for f in result.failures()]
        assert mentions.get(CHANNEL, THREAD) is None

    check(runs, a_thread_not_read_raises_why_and_is_not_remembered)


@pytest.mark.parametrize("bots", [True, False])
def test_a_thread_told_of_once_is_not_read_again(bots: bool):
    # Read again, the parent would say the opposite.
    slack = Threads({"ts": THREAD, "user": PERSON if bots else BOT, "text": "hello"})
    mentions = ParentMentions()
    mentions.remember(CHANNEL, THREAD, bots)
    asked = is_addressed_to_bot(
        slack,
        IN_THREAD,
        channel_id=CHANNEL,
        bot_user_id=BOT,
        parent_mentions=mentions,
    )
    assert asyncio.run(asked) is bots
