"""Whether a post is meant for the bot, and the conversation it belongs to.

Slack is a fake holding one thread, which counts what is asked of it.
"""

from __future__ import annotations

import asyncio
from itertools import product

import pytest
from slack_sdk.errors import SlackApiError
from slack_sdk.web.async_client import AsyncWebClient
from slack_sdk.web.async_slack_response import AsyncSlackResponse
from test_reply_failures import response, slack_error

from cobito._threads import ParentMentions, get_replies, is_addressed_to_bot

BOT = "U0BOT"
CHANNEL = "C0AAA0001"
PARENT = {"ts": "1.0", "user": "U1", "text": "a talk among people"}
REPLIES = [{"ts": f"1.{n}", "user": "U2", "text": f"reply {n}"} for n in range(1, 4)]


class Thread(AsyncWebClient):
    """One thread in a channel, with a post made before it."""

    def __init__(self, parent: dict) -> None:
        super().__init__()
        self.parent = parent
        self.asked = 0
        self.down = False

    async def conversations_history(self, **kwargs: object) -> AsyncSlackResponse:
        self.asked += 1
        if self.down:
            raise slack_error("internal_error")
        assert kwargs["channel"] == CHANNEL
        posts = [self.parent, {"ts": "0.5", "user": BOT, "text": f"<@{BOT}>"}]
        upto = [post for post in posts if post["ts"] <= str(kwargs["latest"])]
        if not kwargs.get("inclusive"):
            upto = [post for post in upto if post["ts"] != kwargs["latest"]]
        limit = kwargs["limit"]
        assert isinstance(limit, int)
        return response({"ok": True, "messages": upto[:limit]})

    async def conversations_replies(self, **kwargs: object) -> AsyncSlackResponse:
        self.asked += 1
        assert (kwargs["channel"], kwargs["ts"]) == (CHANNEL, PARENT["ts"])
        messages = [self.parent, *REPLIES]
        if kwargs.get("include_all_metadata"):
            messages = [{**message, "metadata": {}} for message in messages]
        return response({"ok": True, "messages": messages})


def addressed(slack: Thread, payload: dict, known: ParentMentions) -> bool:
    return asyncio.run(
        is_addressed_to_bot(
            slack,
            payload,
            channel_id=CHANNEL,
            bot_user_id=BOT,
            parent_mentions=known,
        )
    )


def test_a_post_is_for_the_bot_when_it_or_its_thread_is_addressed_to_it():
    texts = {"hi": False, f"<@{BOT}> hi": True}
    places = {"channel": False, "im": True}
    threads = {
        "outside a thread": (None, False),
        "a thread among people": (PARENT, False),
        "a thread that mentions the bot": ({**PARENT, "text": f"<@{BOT}>"}, True),
        "a thread the bot started": ({**PARENT, "user": BOT}, True),
    }
    for text, place, thread in product(texts, places, threads):
        parent, bots = threads[thread]
        payload = {"ts": "1.9", "user": "U2", "text": text, "channel_type": place}
        if parent is not None:
            payload["thread_ts"] = parent["ts"]

        found = addressed(Thread(parent or PARENT), payload, ParentMentions())

        assert found == (texts[text] or places[place] or bots), (text, place, thread)


@pytest.mark.parametrize("bots", [True, False])
def test_a_threads_parent_is_asked_for_once(bots: bool):
    slack = Thread({**PARENT, "user": BOT} if bots else PARENT)
    known = ParentMentions()
    payload = {"ts": "1.9", "thread_ts": "1.0", "user": "U2", "text": "hi"}

    assert [addressed(slack, payload, known) for _ in range(3)] == [bots] * 3
    assert slack.asked == 1


def test_a_parent_that_could_not_be_read_is_asked_for_again():
    slack = Thread({**PARENT, "user": BOT})
    known = ParentMentions()
    payload = {"ts": "1.9", "thread_ts": "1.0", "user": "U2", "text": "hi"}

    slack.down = True
    with pytest.raises(SlackApiError):
        addressed(slack, payload, known)
    slack.down = False

    assert addressed(slack, payload, known)


def test_a_post_in_a_thread_brings_the_thread_and_its_metadata():
    payload = {"ts": "1.3", "thread_ts": "1.0", "user": "U2", "text": "reply 3"}

    replies = asyncio.run(
        get_replies(Thread(PARENT), payload, channel_id=CHANNEL, user_id="U2")
    )

    assert replies == [{**message, "metadata": {}} for message in (PARENT, *REPLIES)]


def test_a_post_outside_a_thread_is_the_whole_conversation():
    slack = Thread(PARENT)
    payload = {"ts": "2.0", "user": "U2", "text": "hello"}

    [reply] = asyncio.run(get_replies(slack, payload, channel_id=CHANNEL, user_id="U2"))

    assert (reply["user"], reply["text"]) == ("U2", "hello")
    assert slack.asked == 0
