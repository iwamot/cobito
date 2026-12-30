"""Pure logic for reading a thread from Slack: what is asked, and what the answer tells."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import TypeGuard

from cobito._events_logic import is_own_post, is_post_mentioned
from cobito._fields_logic import text_in

# The page asked of conversations.replies. 1000 is the cap it accepts, and a
# page is taken from the thread's newest end, so this is also the most
# replies any answer is built from.
MAX_THREAD_REPLIES = 1000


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
        "text": payload.get("text"),
        "blocks": payload.get("blocks"),
        "attachments": payload.get("attachments"),
        "user": user_id,
        "bot_id": payload.get("bot_id"),
        "files": payload.get("files"),
    }


def with_files(reply: dict, files: list[dict]) -> dict:
    """
    Take a reply with what was found out about its files.

    Args:
        reply (dict): A Slack reply.
        files (list[dict]): Its files, as looked up.

    Returns:
        dict: The reply with these files.
    """
    return {**reply, "files": files}


def file_as_told(file: dict, told: object) -> dict:
    """
    Take a file by what Slack told of it when asked.

    Args:
        file (dict): The file, as it came.
        told (object): What Slack told of it; None when it could not be asked.

    Returns:
        dict: The file as told, or as it came when nothing was.
    """
    return told if isinstance(told, dict) else file


def with_newest[K, V](
    kept: Mapping[K, V], key: K, value: V, *, size: int
) -> dict[K, V]:
    """
    Keep one thing more, letting go of the oldest where there is no room.

    Args:
        kept (Mapping[K, V]): What is kept, oldest first.
        key (K): What to keep it under. One that is there already stays where
            it is.
        value (V): What to keep.
        size (int): How many to keep at most, from 1.

    Returns:
        dict[K, V]: What is kept then.
    """
    more = {**kept, key: value}
    return dict(list(more.items())[-size:])


def awaits_file_info(file: object) -> TypeGuard[dict]:
    """
    Tell whether a file is known by its ID alone until it is looked up.

    Slack sends an event about a file first shared in a Slack Connect channel
    without saying anything of the file but its ID, and has the app ask
    `files.info` for the rest. A thread read from Slack has it all.

    Args:
        file (object): An entry of a post's `files`.

    Returns:
        bool: True if `files.info` is to be asked about it. One without an ID
            cannot be asked about.
    """
    return (
        isinstance(file, dict)
        and file.get("file_access") == "check_file_info"
        and text_in(file, "id") is not None
    )
