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

import re
from collections.abc import Mapping

from cobito._events_logic import is_own_post
from cobito._fields_logic import fields_in, text_in
from cobito._replies_logic import is_bot_reply, start_on_a_person

# A Slack timestamp: seconds, and mostly a fraction.
_TS = re.compile(r"[0-9]{1,20}(\.[0-9]+)?")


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
        if (ts := _ts_in(reply, "ts")) is not None and ts >= oldest
    ]
    return start_on_a_person(kept, bot_user_id=bot_user_id)


def _latest_cut(
    replies: list[dict], bot_user_id: str | None, event_type: str
) -> tuple[int, int] | None:
    """Find the cut the newest of the bot's replies records, if any does."""
    for reply in reversed(replies):
        if not is_own_post(bot_user_id, reply):
            continue
        metadata = fields_in(reply, "metadata")
        if metadata.get("event_type") != event_type:
            continue
        oldest = _ts_in(fields_in(metadata, "event_payload"), "oldest_ts")
        if oldest is not None:
            return oldest
    return None


def _ts_in(data: Mapping, key: str) -> tuple[int, int] | None:
    """Read a field that holds a Slack timestamp; None when there is none there."""
    ts = text_in(data, key)
    return None if ts is None else _ts_key(ts)


def _is_ts(value: str) -> bool:
    """Tell whether text is written as a Slack timestamp."""
    return _TS.fullmatch(value) is not None


def _ts_key(ts: str) -> tuple[int, int] | None:
    """Order Slack timestamps as numbers rather than as text; None for no timestamp."""
    if not _is_ts(ts):
        return None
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
    starts = _possible_starts(replies, bot_user_id)
    start = 0
    total, following = 1, 2
    for _ in range(attempt):
        if not starts:
            return None
        start = next((index for index in starts if index >= total), starts[-1])
        starts = [index for index in starts if index > start]
        while total <= start:
            total, following = following, total + following
    return replies[start:]


def _possible_starts(replies: list[dict], bot_user_id: str | None) -> list[int]:
    """
    Find where a shortened conversation can open, oldest first.

    That is after its first reply, on one that is not the bot's, and no later
    than the newest reply the bot did not post, which is being answered.
    """
    asked = max(
        (
            index
            for index, reply in enumerate(replies)
            if not is_own_post(bot_user_id, reply)
        ),
        default=len(replies) - 1,
    )
    return [
        index
        for index, reply in enumerate(replies[: asked + 1])
        if index and not is_bot_reply(reply, bot_user_id)
    ]


def try_after_failure(
    replies: list[dict],
    *,
    failed: int,
    arrived: bool,
    resendable: bool,
    bot_user_id: str | None,
    event_type: str,
) -> tuple[list[dict], dict | None] | None:
    """
    Say what to send of a conversation after a try of it failed, if anything.

    The conversation is sent whole twice, so that a passing failure costs
    nothing, and then with its oldest replies dropped (`drop_older_replies`),
    until there is nothing more to drop. Nothing is sent again once the reply
    has started, nor after a failure that is not worth it.

    Args:
        replies (list[dict]): The conversation, as Slack replies in
            chronological order.
        failed (int): How many tries have failed so far.
        arrived (bool): Whether anything of the reply arrived before that.
        resendable (bool): Whether the failure is worth another try.
        bot_user_id (str | None): The bot's own user ID.
        event_type (str): The app's metadata event type for cuts.

    Returns:
        tuple[list[dict], dict | None] | None: The replies to send, and the
            metadata recording where they were cut, which is None for the
            whole conversation and for one that opens on a reply without a
            timestamp; or None when nothing is to be sent.
    """
    if arrived or not resendable:
        return None
    if failed <= 1:
        return replies, None
    shorter = drop_older_replies(replies, bot_user_id=bot_user_id, attempt=failed - 1)
    if shorter is None:
        return None
    ts = text_in(shorter[0], "ts")
    if ts is None:
        return shorter, None
    return shorter, history_cut_metadata(ts, event_type=event_type)
