"""Pure logic for deciding whether to answer a Slack post, and where.

Everything here reads the event payload or the request's headers alone, so
it works the same under Bolt or anything else that hands over Slack's
events.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

# The page asked of conversations.replies. 1000 is the cap it accepts, and a
# page is taken from the thread's newest end, so this is also the most
# replies any answer is built from.
MAX_THREAD_REPLIES = 1000


def is_retried_request(headers: Mapping[str, Sequence[str]]) -> bool:
    """
    Tell whether a request is Slack redelivering an event it sent before.

    Slack redelivers an Events API event whose ack it never saw: over HTTP
    when the ack misses its 3-second window, over Socket Mode when a
    connection swap eats it. The first delivery has usually handed the work
    off already, so answering the redelivery would reply twice. Over HTTP
    the redelivery carries an `x-slack-retry-num` header, 1 and up; over
    Socket Mode, Bolt mirrors the envelope's `retry_attempt` into the same
    header, and that is 0 on the first delivery — so the value, not the
    header's presence, marks a redelivery. Header names are expected in
    lowercase, as Bolt normalizes them.

    Args:
        headers (Mapping[str, Sequence[str]]): The request headers, each name
            with its values.

    Returns:
        bool: True if the request is a redelivery.
    """
    values = headers.get("x-slack-retry-num")
    if not values:
        return False
    return values[0] != "0"


def is_post_from_bot(payload: dict) -> bool:
    """
    Tell whether a post was made by a bot or an app.

    Args:
        payload (dict): The Slack post payload.

    Returns:
        bool: True if the post carries a `bot_id`.
    """
    return payload.get("bot_id") is not None


def is_post_in_dm(payload: dict) -> bool:
    """
    Tell whether a post was made in a direct message with the bot.

    Args:
        payload (dict): The Slack post payload.

    Returns:
        bool: True if the post's channel is a DM.
    """
    return payload.get("channel_type") == "im"


def is_post_mentioned(bot_user_id: str | None, post: dict | None) -> bool:
    """
    Tell whether a post mentions the bot.

    Args:
        bot_user_id (str | None): The bot's own user ID.
        post (dict | None): The Slack post, if there is one.

    Returns:
        bool: True if the post's text mentions the bot.
    """
    return post is not None and f"<@{bot_user_id}>" in post.get("text", "")


def is_own_post(bot_user_id: str | None, post: dict | None) -> bool:
    """
    Tell whether a post was made by the bot itself.

    Args:
        bot_user_id (str | None): The bot's own user ID.
        post (dict | None): The Slack post, if there is one.

    Returns:
        bool: True if the post's author is the bot.
    """
    return (
        bot_user_id is not None and post is not None and post.get("user") == bot_user_id
    )


def parent_is_bots(bot_user_id: str | None, posts: Sequence[dict]) -> bool:
    """
    Tell whether a thread's parent post makes the thread the bot's.

    It does when it mentions the bot or was made by the bot.

    Args:
        bot_user_id (str | None): The bot's own user ID.
        posts (Sequence[dict]): What reading the parent gave: the parent
            first, or nothing when there is none to read.

    Returns:
        bool: True if the thread is the bot's.
    """
    parent = posts[0] if posts else None
    return is_post_mentioned(bot_user_id, parent) or is_own_post(bot_user_id, parent)


def determine_thread_ts_to_reply(payload: dict) -> str:
    """
    Say which thread to reply in.

    The reply always goes in a thread, in channels and DMs alike: one thread
    is one conversation, and Slack streams a reply only into a thread. A
    post outside a thread starts a new conversation under its own timestamp.

    Args:
        payload (dict): The Slack post payload.

    Returns:
        str: The thread timestamp to reply in.
    """
    thread_ts = payload.get("thread_ts")
    return thread_ts if isinstance(thread_ts, str) else payload["ts"]


def build_reply_from_post(payload: dict, user_id: str) -> dict:
    """
    Take a post outside a thread as the reply that opens a conversation.

    The blocks and attachments travel with the text: they hold what the post
    shows, a forwarded message included, where the text is only Slack's
    summary of it. The post then reads the same whether it is the whole
    conversation or the first line of one.

    Args:
        payload (dict): The event payload of the post.
        user_id (str): The ID of the user who made the post.

    Returns:
        dict: The post in the shape of a reply from the thread.
    """
    return {
        "text": payload["text"],
        "blocks": payload.get("blocks"),
        "attachments": payload.get("attachments"),
        "user": user_id,
        "bot_id": payload.get("bot_id"),
        "files": payload.get("files"),
    }
