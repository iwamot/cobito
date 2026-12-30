"""Pure logic for a Slack post: who made it, whom it is meant for, and its thread.

It takes an event's payload or the request's headers alone, so it works the
same under Bolt or anything else that hands over Slack's events.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from cobito._fields_logic import text_in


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
    return f"<@{bot_user_id}>" in (text_in(post, "text") or "")


def is_addressed_directly(bot_user_id: str | None, payload: dict) -> bool:
    """
    Tell whether a post says by itself that it is meant for the bot.

    Args:
        bot_user_id (str | None): The bot's own user ID.
        payload (dict): The Slack post payload.

    Returns:
        bool: True if it mentions the bot or was made in a DM with it.
    """
    return is_post_mentioned(bot_user_id, payload) or is_post_in_dm(payload)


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


def determine_thread_ts_to_reply(payload: dict) -> str | None:
    """
    Say which thread to reply in.

    The reply always goes in a thread, in channels and DMs alike: one thread
    is one conversation, and Slack streams a reply only into a thread. A
    post outside a thread starts a new conversation under its own timestamp.

    Args:
        payload (dict): The Slack post payload.

    Returns:
        str | None: The thread timestamp to reply in, or None for a post that
            says neither its thread nor its own timestamp.
    """
    return thread_of(payload) or text_in(payload, "ts")


def thread_of(payload: dict) -> str | None:
    """
    Say which thread a post was made in.

    Args:
        payload (dict): The Slack post payload.

    Returns:
        str | None: The thread's timestamp, or None for a post outside one.
    """
    return text_in(payload, "thread_ts")


def addressed_or_thread_to_ask(bot_user_id: str | None, payload: dict) -> bool | str:
    """
    Tell whether a post is meant for the bot, as far as the post itself says.

    Args:
        bot_user_id (str | None): The bot's own user ID.
        payload (dict): The Slack post payload.

    Returns:
        bool | str: Whether it is; or, where the post alone does not say, the
            timestamp of the thread whose parent post does.
    """
    if is_addressed_directly(bot_user_id, payload):
        return True
    thread_ts = thread_of(payload)
    return False if thread_ts is None else thread_ts
