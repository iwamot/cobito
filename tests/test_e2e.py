"""The one way everything goes when all is well, with the real SDK over HTTP.

Slack is a small server that keeps one thread. Everything else is real.
"""

from __future__ import annotations

import asyncio
import json

from aiohttp import web
from slack_sdk.web.async_client import AsyncWebClient

from cobito import (
    ParentMentions,
    ReplyRenderer,
    TextDelta,
    build_reply_text,
    get_replies,
    is_addressed_to_bot,
    streamed_reply,
    waiting_reaction,
)

BOT = "U0BOT"
QUESTION = {"ts": "1.0", "thread_ts": "1.0", "user": "U0ANN", "text": f"<@{BOT}> Hi"}


class Slack:
    """One thread, as Slack keeps it."""

    def __init__(self) -> None:
        self.reply = ""
        self.calls: list[str] = []

    async def answer(self, request: web.Request) -> web.Response:
        """Do what a Web API call asks."""
        method = request.match_info["method"]
        self.calls.append(method)
        if method == "conversations.replies":
            return web.json_response({"ok": True, "messages": [QUESTION]})
        if method.startswith("chat."):
            given = json.loads(await request.text())
            self.reply += "".join(chunk["text"] for chunk in given["chunks"])
        return web.json_response({"ok": True, "ts": "2.0"})


async def _answer_mention(client: AsyncWebClient) -> None:
    """Echo a mention, the way an app answers one."""
    assert await is_addressed_to_bot(
        client,
        QUESTION,
        channel_id="C1",
        bot_user_id=BOT,
        parent_mentions=ParentMentions(),
    )
    async with (
        streamed_reply(
            client,
            channel="C1",
            thread_ts="1.0",
            recipient_team_id="T1",
            recipient_user_id="U0ANN",
            buffer_size=1,
        ) as stream,
        waiting_reaction(client, channel_id="C1", message_ts="1.0"),
    ):
        [asked] = await get_replies(client, QUESTION, channel_id="C1", user_id="U0ANN")
        renderer = ReplyRenderer(stream)
        for text in ("You said: ", build_reply_text(asked, bot_user_id=BOT)):
            await renderer.handle(TextDelta(text))
        await renderer.finish()


async def _serve(slack: Slack) -> None:
    """Have a mention answered with this Slack."""
    app = web.Application()
    app.router.add_route("*", "/api/{method}", slack.answer)
    runner = web.AppRunner(app)
    await runner.setup()
    try:
        await web.TCPSite(runner, "127.0.0.1", 0).start()
        port = runner.addresses[0][1]
        await _answer_mention(AsyncWebClient(base_url=f"http://127.0.0.1:{port}/api/"))
    finally:
        await runner.cleanup()


def test_a_mention_is_answered_in_its_thread():
    slack = Slack()
    asyncio.run(_serve(slack))

    assert slack.reply == f"You said: @U0ANN: @{BOT} Hi"
    assert slack.calls == [
        "reactions.add",
        "conversations.replies",
        "chat.startStream",
        "chat.appendStream",
        "chat.stopStream",
        "reactions.remove",
    ]
