"""Pure logic for requests that reach the bot from outside Slack.

A request asks the bot to answer in a channel without anyone mentioning it,
as a message on a queue. The answer opens with a post made by the bot — the
request's Slack message, or its prompt when it has none — and the reply
streams into that post's thread, as a reply to a mention does. The opening
post stays in the thread, so later turns read what the bot was asked; and
since the bot made it, people carry the thread on without mentioning the bot.
Its words are the request's and not the bot's, so it is read as a message
from nobody in particular (`is_bot_reply`).
"""

from __future__ import annotations

import json
from dataclasses import dataclass

from cobito._fields_logic import NoTimestampError, text_in, ts_of_message
from cobito._replies_logic import is_opening_post


class NotARequestError(ValueError):
    """A queued message's body that is not a request. No later try reads it
    differently, so it is not worth delivering again."""


@dataclass(frozen=True)
class QueuedRequest:
    """A request for the bot, read from a queued message.

    Attributes:
        channel (str): The ID of the channel to answer in.
        prompt (str): What the bot is asked, handed to the agent as a message
            from nobody in particular.
        slack_message (str | None): What the opening post reads, as Markdown.
            The prompt is posted when there is none.
        thread_ts (str | None): The thread to answer in, when the request
            carries on an existing one.
    """

    channel: str
    prompt: str
    slack_message: str | None = None
    thread_ts: str | None = None


def parse_queued_request(body: str) -> QueuedRequest | NotARequestError:
    """
    Read a queued message's body as a request.

    The body is a JSON object with `channel` and `prompt`, and optionally
    `slack_message` and `thread_ts`, all strings. Other keys are left alone. A
    request is nobody's in particular: whoever sends it is no Slack user
    anything can verify.

    Args:
        body (str): The message body.

    Returns:
        QueuedRequest | NotARequestError: The request it carries; or the
            error, returned rather than raised, when it is not such an object.
    """
    try:
        data = json.loads(body)
    except (ValueError, RecursionError):
        return NotARequestError("A queued request is JSON.")
    if not isinstance(data, dict):
        return NotARequestError("A queued request is a JSON object.")
    channel = _string(data, "channel")
    if isinstance(channel, NotARequestError):
        return channel
    prompt = _string(data, "prompt")
    if isinstance(prompt, NotARequestError):
        return prompt
    slack_message = _optional_string(data, "slack_message")
    if isinstance(slack_message, NotARequestError):
        return slack_message
    thread_ts = _optional_string(data, "thread_ts")
    if isinstance(thread_ts, NotARequestError):
        return thread_ts
    return QueuedRequest(channel, prompt, slack_message, thread_ts)


def opening_text(request: QueuedRequest) -> str:
    """
    Say what the post opening the answer reads.

    Args:
        request (QueuedRequest): The request being answered.

    Returns:
        str: The opening post's Markdown: the Slack message, or the prompt
            when there is none.
    """
    return request.slack_message or request.prompt


def thread_of_answer(request: QueuedRequest, answer: object) -> str | NoTimestampError:
    """
    Tell which thread the answer to a request goes in.

    Args:
        request (QueuedRequest): The request being answered.
        answer (object): What Slack answered to posting the opening.

    Returns:
        str | NoTimestampError: The timestamp of the thread the request names,
            or of the one that the opening starts; or, returned rather than
            raised, that Slack did not say which that is.
    """
    return request.thread_ts or ts_of_message(answer)


def add_request(
    replies: list[dict], request: QueuedRequest, *, bot_user_id: str | None
) -> list[dict]:
    """
    Put a request after the thread its opening was posted in.

    The request is nobody's, so it carries no user, and reaches the agent as
    its words alone. An opening that posted the prompt gives way to it, so
    that the agent is not told the same thing twice. That is the newest
    opening, which people may have written after already.

    Args:
        replies (list[dict]): The thread's replies, the opening among them.
        request (QueuedRequest): The request being answered.
        bot_user_id (str | None): The bot's own user ID.

    Returns:
        list[dict]: The replies, ending on the request.
    """
    openings = [
        index
        for index, reply in enumerate(replies)
        if is_opening_post(reply, bot_user_id)
    ]
    repeated = openings[-1:] if not request.slack_message else []
    kept = [reply for index, reply in enumerate(replies) if index not in repeated]
    ts = text_in(replies[-1], "ts") if replies else None
    return [*kept, {"text": request.prompt, "ts": ts}]


def _string(data: dict, key: str) -> str | NotARequestError:
    value = data.get(key)
    if not isinstance(value, str):
        return NotARequestError(f"A queued request's `{key}` is a string.")
    return value


def _optional_string(data: dict, key: str) -> str | NotARequestError | None:
    return None if data.get(key) is None else _string(data, key)


def is_done_with(outcome: str | Exception) -> bool:
    """
    Tell whether a queued message is done with by what came of it.

    Args:
        outcome (str | Exception): The thread its answer was opened in, what
            opening it failed with, or that it is not a request.

    Returns:
        bool: True when it comes off the queue: its answer was opened, or no
            later delivery makes it a request.
    """
    return isinstance(outcome, (str, NotARequestError))
