"""Reading a Slack thread, and telling whether a post is meant for the bot."""

from __future__ import annotations

import logging

from slack_sdk.web.async_client import AsyncWebClient

from cobito._events_logic import (
    MAX_THREAD_REPLIES,
    build_reply_from_post,
    is_post_in_dm,
    is_post_mentioned,
    parent_is_bots,
)
from cobito._thread_logic import awaits_file_info

logger = logging.getLogger(__name__)


class ParentMentions:
    """Whether each thread's parent post makes the thread the bot's, as found so far.

    A parent post does when it mentions the bot or was made by the bot.

    Without this, every reply in every thread the bot can see would cost a
    conversations.history call. A parent edited after the first check can
    leave a stale entry; accepted, since edits to thread parents are rare
    and it lasts only as long as the caller keeps it — typically one per
    bot, made at startup. The oldest entries fall out once it is full.
    """

    def __init__(self, max_size: int = 1000) -> None:
        """
        Start with nothing found.

        Args:
            max_size (int): How many threads to remember at most.
        """
        self._max_size = max_size
        self._mentioned: dict[tuple[str, str], bool] = {}

    def get(self, channel_id: str, thread_ts: str) -> bool | None:
        """
        Give what was found for a thread, if anything was.

        Args:
            channel_id (str): The thread's channel.
            thread_ts (str): The thread's timestamp.

        Returns:
            bool | None: Whether its parent makes the thread the bot's, or
                None when the thread has not been checked.
        """
        return self._mentioned.get((channel_id, thread_ts))

    def remember(self, channel_id: str, thread_ts: str, mentioned: bool) -> None:
        """
        Keep what was found for a thread, making room if it is full.

        Args:
            channel_id (str): The thread's channel.
            thread_ts (str): The thread's timestamp.
            mentioned (bool): Whether its parent makes the thread the bot's.

        Returns:
            None
        """
        key = (channel_id, thread_ts)
        if key not in self._mentioned and len(self._mentioned) >= self._max_size:
            del self._mentioned[next(iter(self._mentioned))]
        self._mentioned[key] = mentioned


async def is_addressed_to_bot(
    client: AsyncWebClient,
    payload: dict,
    *,
    channel_id: str,
    bot_user_id: str | None,
    parent_mentions: ParentMentions,
) -> bool:
    """
    Tell whether a post is meant for the bot.

    It is when it mentions the bot, when it is made in a DM with the bot, or
    when it is made in a thread whose parent post mentions the bot or was
    made by the bot. A thread the bot started is one people continue
    without mentioning it.

    Args:
        client (AsyncWebClient): The Slack Web API client.
        payload (dict): The Slack post payload.
        channel_id (str): The ID of the channel the post was made in.
        bot_user_id (str | None): The bot's own user ID.
        parent_mentions (ParentMentions): What is known of threads' parent
            posts, kept by the caller across posts.

    Returns:
        bool: True if the bot should answer the post.
    """
    return (
        is_post_mentioned(bot_user_id, payload)
        or is_post_in_dm(payload)
        or await _is_bots_thread(
            client,
            payload,
            channel_id=channel_id,
            bot_user_id=bot_user_id,
            parent_mentions=parent_mentions,
        )
    )


async def get_replies(
    client: AsyncWebClient,
    payload: dict,
    *,
    channel_id: str,
    user_id: str,
) -> list[dict]:
    """
    Read the replies that make up the conversation a post belongs to.

    One thread is one conversation: a post inside a thread brings the whole
    thread, and a post outside a thread (a channel mention or a new DM
    message) starts a new conversation from that post alone. Slack's event
    tells a file first shared in a Slack Connect channel by its ID alone, so
    such a file of a post outside a thread is looked up.

    A thread comes back as its newest page — its parent and its most recent
    replies, up to `MAX_THREAD_REPLIES` — with message metadata, so that
    `apply_history_cut` can read where it was last cut. A thread that long
    has lost its early replies to the payload budget anyway.

    Args:
        client (AsyncWebClient): The Slack Web API client.
        payload (dict): The Slack post payload.
        channel_id (str): The ID of the channel the post was made in.
        user_id (str): The ID of the user who made the post.

    Returns:
        list[dict]: The replies, in chronological order.
    """
    thread_ts = payload.get("thread_ts")
    if not isinstance(thread_ts, str):
        reply = build_reply_from_post(payload, user_id)
        if reply["files"]:
            reply["files"] = [
                await _with_file_info(client, file) for file in reply["files"]
            ]
        return [reply]
    response = await client.conversations_replies(
        channel=channel_id,
        ts=thread_ts,
        limit=MAX_THREAD_REPLIES,
        include_all_metadata=True,
    )
    return response.get("messages", [])


async def _with_file_info(client: AsyncWebClient, file: object) -> object:
    """
    Fill in a file that Slack's event tells by its ID alone.

    One that cannot be looked up, such as without the `files:read` scope, is
    left as it came: a file is worth a call, never a failed reply.
    """
    if not awaits_file_info(file):
        return file
    try:
        return (await client.files_info(file=file["id"]))["file"]
    except Exception:
        logger.warning("Failed to look up %s", file["id"], exc_info=True)
        return file


async def _is_bots_thread(
    client: AsyncWebClient,
    payload: dict,
    *,
    channel_id: str,
    bot_user_id: str | None,
    parent_mentions: ParentMentions,
) -> bool:
    """Tell whether the thread's parent post mentions the bot or is the bot's own."""
    thread_ts = payload.get("thread_ts")
    if not isinstance(thread_ts, str):
        return False
    cached = parent_mentions.get(channel_id, thread_ts)
    if cached is not None:
        return cached
    response = await client.conversations_history(
        channel=channel_id, latest=thread_ts, limit=1, inclusive=True
    )
    bots = parent_is_bots(bot_user_id, response.get("messages", []))
    parent_mentions.remember(channel_id, thread_ts, bots)
    return bots
