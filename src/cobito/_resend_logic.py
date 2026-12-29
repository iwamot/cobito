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

What is kept opens on a person's reply, or on what reached the bot from
outside Slack: the bot's replies that a try would open on are dropped with it.
"""

from __future__ import annotations

from cobito._events_logic import is_own_post
from cobito._thread_logic import is_bot_reply, start_on_a_person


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
    older than the reply it names is left out, and so are the bot's replies
    that would then open the conversation. A conversation never cut is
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
    kept = [
        reply
        for reply in replies
        if isinstance(reply.get("ts"), str) and _ts_key(reply["ts"]) >= oldest
    ]
    return start_on_a_person(kept, bot_user_id=bot_user_id)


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


def drop_older_replies(
    replies: list[dict], *, bot_user_id: str | None, attempt: int
) -> list[dict] | None:
    """
    Drop the oldest replies of a conversation for one dropping try.

    The tries drop 1, 2, 3, 5, 8, ... in all — the Fibonacci numbers without
    the repeated 1 — and then whatever replies of the bot's come next, so
    that what is sent opens on a person's reply. The newest reply that the bot
    did not post is always kept: an opening posted after it is not what is
    being answered. A number that comes to the same conversation as
    the one before is passed over, so every try sends less.

    Args:
        replies (list[dict]): Slack replies in chronological order.
        bot_user_id (str | None): The bot's own user ID.
        attempt (int): Which dropping try this is, from 1.

    Returns:
        list[dict] | None: The newer replies, or None when the previous try
            already left as little as there can be, so there is nothing more
            to drop.
    """
    asked = max(
        (
            index
            for index, reply in enumerate(replies)
            if not is_own_post(bot_user_id, reply)
        ),
        default=len(replies) - 1,
    )
    starts = [
        index
        for index, reply in enumerate(replies[: asked + 1])
        if index and not is_bot_reply(reply, bot_user_id)
    ]
    total, following = 1, 2
    for _ in range(attempt):
        if not starts:
            return None
        start = next((index for index in starts if index >= total), starts[-1])
        starts = [index for index in starts if index > start]
        while total <= start:
            total, following = following, total + following
    return replies[start:]


def next_try(
    replies: list[dict], *, bot_user_id: str | None, event_type: str, failed: int
) -> tuple[list[dict], dict | None] | None:
    """
    Say what to send of a conversation after so many tries of it failed.

    The conversation is sent whole twice, so that a passing failure costs
    nothing, and then with its oldest replies dropped (`drop_older_replies`),
    until there is nothing more to drop.

    Args:
        replies (list[dict]): The conversation, as Slack replies in
            chronological order.
        bot_user_id (str | None): The bot's own user ID.
        event_type (str): The app's metadata event type for cuts.
        failed (int): How many tries have failed so far.

    Returns:
        tuple[list[dict], dict | None] | None: The replies to send, and the
            metadata recording where they were cut, which is None for the
            whole conversation; or None when there is nothing left to try.
    """
    if failed < 2:
        return replies, None
    shorter = drop_older_replies(replies, bot_user_id=bot_user_id, attempt=failed - 1)
    if shorter is None:
        return None
    return shorter, history_cut_metadata(shorter[0]["ts"], event_type=event_type)
