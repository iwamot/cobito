"""Reading a Slack thread, and telling whether a post is meant for the bot."""

from __future__ import annotations

from slack_sdk.web.async_client import AsyncWebClient

from cobito._events_logic import (
    MAX_THREAD_REPLIES,
    build_reply_from_post,
    is_post_in_dm,
    is_post_mentioned,
)

# Whether each thread's parent post mentions the bot, by (channel, thread).
# Without this, every reply in every thread the bot can see would cost a
# conversations.history call. A parent edited after the first check can
# leave a stale entry; accepted, since edits to thread parents are rare and
# the cache only spans the process. Oldest entries fall out first.
_PARENT_MENTION_CACHE_MAX_SIZE = 1000
_parent_mention_cache: dict[tuple[str, str], bool] = {}


async def is_addressed_to_bot(
    client: AsyncWebClient,
    payload: dict,
    *,
    channel_id: str,
    bot_user_id: str | None,
) -> bool:
    """
    Tell whether a post is meant for the bot.

    It is when it mentions the bot, when it is made in a DM with the bot, or
    when it is made in a thread whose parent post mentions the bot.

    Args:
        client (AsyncWebClient): The Slack Web API client.
        payload (dict): The Slack post payload.
        channel_id (str): The ID of the channel the post was made in.
        bot_user_id (str | None): The bot's own user ID.

    Returns:
        bool: True if the bot should answer the post.
    """
    return (
        is_post_mentioned(bot_user_id, payload)
        or is_post_in_dm(payload)
        or await _has_parent_post_mentioned(
            client, payload, channel_id=channel_id, bot_user_id=bot_user_id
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
    message) starts a new conversation from that post alone.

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
        return [build_reply_from_post(payload, user_id)]
    response = await client.conversations_replies(
        channel=channel_id,
        ts=thread_ts,
        limit=MAX_THREAD_REPLIES,
        include_all_metadata=True,
    )
    return response.get("messages", [])


async def _has_parent_post_mentioned(
    client: AsyncWebClient,
    payload: dict,
    *,
    channel_id: str,
    bot_user_id: str | None,
) -> bool:
    """Tell whether the parent post of the thread mentions the bot."""
    thread_ts = payload.get("thread_ts")
    if not isinstance(thread_ts, str):
        return False
    key = (channel_id, thread_ts)
    cached = _parent_mention_cache.get(key)
    if cached is not None:
        return cached
    response = await client.conversations_history(
        channel=channel_id, latest=thread_ts, limit=1, inclusive=True
    )
    posts: list[dict] = response.get("messages", [])
    mentioned = is_post_mentioned(bot_user_id, posts[0] if posts else None)
    if len(_parent_mention_cache) >= _PARENT_MENTION_CACHE_MAX_SIZE:
        del _parent_mention_cache[next(iter(_parent_mention_cache))]
    _parent_mention_cache[key] = mentioned
    return mentioned
