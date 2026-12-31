"""The one way everything goes when all is well, with the real SDK over HTTP.

Slack is a small server that keeps one thread. Everything else is real.
"""

from __future__ import annotations

import asyncio
import json
from base64 import b64encode

from aiohttp import web
from slack_sdk.web.async_client import AsyncWebClient

from cobito import (
    FileToFetch,
    ParentMentions,
    ReplyRenderer,
    TextDelta,
    build_reply_text,
    fetch_files,
    get_replies,
    is_addressed_to_bot,
    streamed_reply,
    waiting_reaction,
)

BOT = "U0BOT"
BOT_KEY = "xoxb-test"
PNG = b"\x89PNG\r\n\x1a\n"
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

    async def give_file(self, request: web.Request) -> web.Response:
        """Give the file of the thread to whoever has the bot's token."""
        self.calls.append("the file")
        if request.headers.get("Authorization") != f"Bearer {BOT_KEY}":
            return web.Response(status=403)
        return web.Response(body=PNG, content_type="image/png")


async def _answer_mention(client: AsyncWebClient, file: FileToFetch) -> None:
    """Echo a mention and its file, the way an app answers one."""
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
        files = await fetch_files(
            [file], bot_token=BOT_KEY, build=lambda file, data: f" {file.name}: {data}"
        )
        renderer = ReplyRenderer(stream)
        said = build_reply_text(asked, bot_user_id=BOT)
        for text in ("You said: ", said + files[file.file_id]):
            await renderer.handle(TextDelta(text))
        await renderer.finish()


async def _serve(slack: Slack) -> None:
    """Have a mention answered with this Slack."""
    app = web.Application()
    app.router.add_route("*", "/api/{method}", slack.answer)
    app.router.add_get("/cat.png", slack.give_file)
    runner = web.AppRunner(app)
    await runner.setup()
    try:
        await web.TCPSite(runner, "127.0.0.1", 0).start()
        url = f"http://127.0.0.1:{runner.addresses[0][1]}"
        await _answer_mention(
            AsyncWebClient(token=BOT_KEY, base_url=f"{url}/api/"),
            # Made here, as `select_files` takes files on Slack's own host only.
            FileToFetch(
                file_id="F1",
                url=f"{url}/cat.png",
                modality="image",
                format="png",
                name="cat.png",
                editable=False,
            ),
        )
    finally:
        await runner.cleanup()


def test_a_mention_is_answered_in_its_thread():
    slack = Slack()
    asyncio.run(_serve(slack))

    file = b64encode(PNG).decode()
    assert slack.reply == f"You said: @U0ANN: @{BOT} Hi cat.png: {file}"
    assert slack.calls == [
        "reactions.add",
        "conversations.replies",
        "the file",
        "chat.startStream",
        "chat.appendStream",
        "chat.stopStream",
        "reactions.remove",
    ]
