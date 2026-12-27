"""What is taken of a thread when reading it from Slack fails.

A thread that cannot be read is an error: the post must not be answered as
if it stood alone, nor passed over as if it were not for the bot.
"""

from __future__ import annotations

import aiohttp
import pytest
from footfault import Patch, Result, check, run
from slack_sdk.errors import SlackApiError
from slack_sdk.web.async_client import AsyncWebClient
from slack_sdk.web.async_slack_response import AsyncSlackResponse
from test_reply_failures import ANY_CALL, CHANNEL, THREAD, response

from cobito import ParentMentions, get_replies, is_addressed_to_bot

CALL_FAILURES = (SlackApiError, aiohttp.ClientError, TimeoutError)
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

    async def get() -> list[dict] | Exception:
        try:
            return await get_replies(
                slack, IN_THREAD, channel_id=CHANNEL, user_id=PERSON
            )
        except CALL_FAILURES as error:
            return error

    runs = run(get, [Patch(slack.conversations_replies, failures=ANY_CALL)])
    replies = next(runs).return_value
    assert isinstance(replies, list)
    assert replies[0] == parent
    assert "metadata" in replies[1]

    def a_thread_not_read_raises_why(result: Result[list[dict] | Exception]) -> None:
        assert [result.return_value] == [f.effect for f in result.failures()]

    check(runs, a_thread_not_read_raises_why)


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
    parent: dict, bots: bool
):
    slack = Threads({"ts": THREAD, **parent})

    async def ask() -> list[bool | Exception]:
        mentions = ParentMentions()
        answers: list[bool | Exception] = []
        for _ in range(3):
            try:
                answer: bool | Exception = await is_addressed_to_bot(
                    slack,
                    IN_THREAD,
                    channel_id=CHANNEL,
                    bot_user_id=BOT,
                    parent_mentions=mentions,
                )
            except CALL_FAILURES as error:
                answer = error
            answers.append(answer)
        return answers

    def each_ask_raises_why_or_tells_whose_thread_it_is(
        result: Result[list[bool | Exception]],
    ) -> None:
        failed = [f.effect for f in result.failures()]
        left = 3 - len(failed)
        assert result.return_value == [*failed, *[bots] * left]

    def slack_is_not_asked_again_once_it_has_answered(
        result: Result[list[bool | Exception]],
    ) -> None:
        asked = result.calls(to=slack.conversations_history)
        assert len(asked) == min(3, len(result.failed_calls()) + 1)

    check(
        run(ask, [Patch(slack.conversations_history, failures=ANY_CALL)]),
        each_ask_raises_why_or_tells_whose_thread_it_is,
        slack_is_not_asked_again_once_it_has_answered,
    )
