"""Pure logic for requests that reach the bot from outside Slack.

A request asks the bot to answer in a channel without anyone mentioning it,
as a message on a queue. The answer opens with a post of the bot's own —
the request's title in bold, or its text as it came — and the reply streams
into that post's thread, as a reply to a mention does. The opening post
stays in the thread, so later turns read what the bot was asked; and since
the bot made it, people carry the thread on without mentioning the bot.
"""

from __future__ import annotations

import json
from dataclasses import dataclass


class NotARequestError(ValueError):
    """A queued message's body that is not a request. No later try reads it
    differently, so it is not worth delivering again."""


@dataclass(frozen=True)
class QueuedRequest:
    """A request for the bot, read from a queued message.

    Attributes:
        channel (str): The ID of the channel to answer in.
        text (str): What the bot is asked, handed to the agent as a person's
            message.
        title (str | None): A heading for the opening post.
        user (str | None): The ID of the person asking, if anyone is.
        thread_ts (str | None): The thread to answer in, when the request
            carries on an existing one.
    """

    channel: str
    text: str
    title: str | None = None
    user: str | None = None
    thread_ts: str | None = None


def parse_queued_request(body: str) -> QueuedRequest:
    """
    Read a queued message's body as a request.

    The body is a JSON object with `channel` and `text`, and optionally
    `title`, `user`, and `thread_ts`, all strings. Other keys are left alone.

    Args:
        body (str): The message body.

    Returns:
        QueuedRequest: The request it carries.

    Raises:
        NotARequestError: If the body is not such an object.
    """
    try:
        data = json.loads(body)
    except json.JSONDecodeError as error:
        raise NotARequestError("A queued request is JSON.") from error
    if not isinstance(data, dict):
        raise NotARequestError("A queued request is a JSON object.")
    return QueuedRequest(
        channel=_string(data, "channel"),
        text=_string(data, "text"),
        title=_optional_string(data, "title"),
        user=_optional_string(data, "user"),
        thread_ts=_optional_string(data, "thread_ts"),
    )


def opening_text(request: QueuedRequest) -> str:
    """
    Say what the post opening the answer reads.

    The title in bold, when there is one; otherwise the text as it came,
    unbolded, since bold markers around several lines do not hold.

    Args:
        request (QueuedRequest): The request being answered.

    Returns:
        str: The opening post's Markdown.
    """
    return f"**{request.title}**" if request.title else request.text


def _string(data: dict, key: str) -> str:
    value = data.get(key)
    if not isinstance(value, str):
        raise NotARequestError(f"A queued request's `{key}` is a string.")
    return value


def _optional_string(data: dict, key: str) -> str | None:
    return None if data.get(key) is None else _string(data, key)
