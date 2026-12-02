"""Pure logic for resending a conversation the agent could not take.

An agent that fails before it sends anything back may have been handed more
than its model takes, and the app that built the conversation is the one to
make it smaller. It sends the same conversation once more first, so that a
passing failure costs nothing, and then drops the oldest turns, as many in
all as the Fibonacci numbers say: 1, then 2, 3, 5, 8, and so on. A
conversation grows a turn at a time, so one that overflows has usually only
just gone past what fitted the turn before, and dropping a turn or two puts
it back; one far over still gets there in a few more tries. What fitted is
recorded on the reply, in its message metadata,
and the next turn starts from there instead of overflowing again. Nothing of
this is shown in the thread.

The metadata's event type is the app's to name, so that each app reads only
the cuts it recorded itself.

Replies are dropped one by one, whoever wrote them: a thread is not a strict
exchange of questions and answers — people talk among themselves before
calling the bot, and the bot can open a thread itself — so what is kept may
open on the bot's reply as well as on a person's.
"""

from __future__ import annotations


def history_cut_metadata(oldest_ts: str, *, event_type: str) -> dict:
    """
    Build the message metadata recording where a conversation was cut.

    Args:
        oldest_ts (str): The timestamp of the oldest reply that was kept.
        event_type (str): The app's metadata event type for cuts.

    Returns:
        dict: The metadata for chat.stopStream.
    """
    return {"event_type": event_type, "event_payload": {"oldest_ts": oldest_ts}}


def apply_history_cut(
    replies: list[dict], *, bot_user_id: str | None, event_type: str
) -> list[dict]:
    """
    Keep the replies from where the bot last cut this conversation.

    The newest of the bot's replies that records a cut decides: everything
    older than the reply it names is left out. A conversation never cut is
    returned whole.

    Args:
        replies (list[dict]): Slack replies in chronological order, read with
            their metadata.
        bot_user_id (str | None): The bot's own user ID.
        event_type (str): The app's metadata event type for cuts.

    Returns:
        list[dict]: The replies from the recorded cut onwards.
    """
    oldest = _latest_cut(replies, bot_user_id, event_type)
    if oldest is None:
        return replies
    return [
        reply
        for reply in replies
        if isinstance(reply.get("ts"), str) and _ts_key(reply["ts"]) >= oldest
    ]


def _latest_cut(
    replies: list[dict], bot_user_id: str | None, event_type: str
) -> tuple[int, int] | None:
    """Find the cut the newest of the bot's replies records, if any does."""
    for reply in reversed(replies):
        if bot_user_id is None or reply.get("user") != bot_user_id:
            continue
        metadata = reply.get("metadata")
        if not isinstance(metadata, dict):
            continue
        if metadata.get("event_type") != event_type:
            continue
        payload = metadata.get("event_payload")
        oldest = payload.get("oldest_ts") if isinstance(payload, dict) else None
        if isinstance(oldest, str) and _is_ts(oldest):
            return _ts_key(oldest)
    return None


def _is_ts(value: str) -> bool:
    """Tell whether a string has the shape of a Slack timestamp."""
    seconds, dot, fraction = value.partition(".")
    return seconds.isdigit() and (not dot or fraction.isdigit())


def _ts_key(ts: str) -> tuple[int, int]:
    """Order Slack timestamps as numbers rather than as text."""
    seconds, _, fraction = ts.partition(".")
    return int(seconds), int(fraction.ljust(6, "0")[:6]) if fraction else 0


def drop_older_replies(replies: list[dict], *, attempt: int) -> list[dict] | None:
    """
    Drop the oldest replies of a conversation for one dropping try.

    The newest reply is always kept. Of the replies before it, the tries drop
    1, 2, 3, 5, 8, ... in all — the Fibonacci numbers without the repeated
    1, so that every try sends less than the one before — or all of them
    once there are fewer.

    Args:
        replies (list[dict]): Slack replies in chronological order.
        attempt (int): Which dropping try this is, from 1.

    Returns:
        list[dict] | None: The newer replies, or None when the previous try
            already left only the newest reply, so there is nothing more to
            drop.
    """
    older = len(replies) - 1
    previous = 0 if attempt == 1 else _dropped(older, attempt - 1)
    if previous >= older:
        return None
    return replies[_dropped(older, attempt) :]


def _dropped(older: int, attempt: int) -> int:
    """How many of the older replies a dropping try drops in all."""
    total, following = 1, 2
    for _ in range(attempt - 1):
        total, following = following, total + following
    return min(older, total)
