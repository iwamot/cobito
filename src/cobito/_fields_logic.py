"""Pure logic for reading a field of what Slack or AWS sent, whatever it holds."""

from __future__ import annotations

from collections.abc import Mapping


def text_in(data: object, key: str) -> str | None:
    """
    Read a field that holds text.

    Args:
        data (object): What was sent.
        key (str): The field's name.

    Returns:
        str | None: The text, or None when there is none there.
    """
    value = data.get(key) if isinstance(data, Mapping) else None
    return value if isinstance(value, str) else None


class NoTimestampError(ValueError):
    """Slack took a message without saying which one it became."""


def ts_of_message(answer: object) -> str | NoTimestampError:
    """
    Read which message a call to Slack made.

    Args:
        answer (object): What Slack answered.

    Returns:
        str | NoTimestampError: The message's timestamp; or, returned rather
            than raised, that the answer holds none.
    """
    ts = text_in(answer, "ts")
    return NoTimestampError("Slack's answer holds no `ts`.") if ts is None else ts


def fields_in(data: object, key: str) -> Mapping:
    """
    Read a field that holds fields of its own.

    Args:
        data (object): What was sent.
        key (str): The field's name.

    Returns:
        Mapping: Those fields; empty when there are none there.
    """
    value = data.get(key) if isinstance(data, Mapping) else None
    return value if isinstance(value, Mapping) else {}


def entries_in(data: object, key: str) -> list[dict]:
    """
    Read a field that lists things, each with fields of its own.

    Args:
        data (object): What was sent.
        key (str): The field's name.

    Returns:
        list[dict]: Those with fields, in order; empty when there are none
            there.
    """
    value = data.get(key) if isinstance(data, Mapping) else None
    if not isinstance(value, list):
        return []
    return [entry for entry in value if isinstance(entry, dict)]


def files_of(reply: Mapping) -> list[dict]:
    """
    List the files a post or a reply carries.

    Args:
        reply (Mapping): A Slack post or reply.

    Returns:
        list[dict]: The entries of its `files` that describe a file, in order.
    """
    return entries_in(reply, "files")
