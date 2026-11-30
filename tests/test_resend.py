from __future__ import annotations

from copy import deepcopy
from itertools import product

import pytest

from cobito._resend import (
    apply_history_cut,
    drop_older_turns,
    history_cut_metadata,
)

BOT = "UBOT000001"
EVENT = "app_history"
PERSON = "UPERSON001"


def _reply(ts: str, user: str = PERSON, **extra) -> dict:
    return {"ts": ts, "user": user, "text": ts, **extra}


def _ts(replies: list[dict] | None) -> list[str] | None:
    return None if replies is None else [reply["ts"] for reply in replies]


# --- history_cut_metadata / apply_history_cut ---------------------------------


def test_the_cut_is_recorded_as_message_metadata():
    assert history_cut_metadata("1795.000002", event_type=EVENT) == {
        "event_type": "app_history",
        "event_payload": {"oldest_ts": "1795.000002"},
    }


def test_a_thread_never_cut_is_kept_whole():
    replies = [_reply("1.1"), _reply("2.1", BOT), _reply("3.1")]

    assert apply_history_cut(replies, bot_user_id=BOT, event_type=EVENT) == replies


def test_the_newest_recorded_cut_decides():
    replies = [
        _reply("1.000001"),
        _reply(
            "2.000001", BOT, metadata=history_cut_metadata("1.000001", event_type=EVENT)
        ),
        _reply("3.000001"),
        _reply(
            "4.000001", BOT, metadata=history_cut_metadata("3.000001", event_type=EVENT)
        ),
        _reply("5.000001"),
        # A later reply of the bot's that did not cut keeps the cut before it.
        _reply("6.000001", BOT),
        _reply("7.000001"),
    ]
    original = deepcopy(replies)

    assert _ts(apply_history_cut(replies, bot_user_id=BOT, event_type=EVENT)) == [
        "3.000001",
        "4.000001",
        "5.000001",
        "6.000001",
        "7.000001",
    ]
    assert replies == original


def test_timestamps_are_compared_as_numbers():
    # As text, "10.5" sorts before "9.5"; as a time it comes after.
    replies = [
        _reply("9.500000"),
        _reply("10.500000"),
        _reply(
            "11.000000", BOT, metadata=history_cut_metadata("10.5", event_type=EVENT)
        ),
    ]

    assert _ts(apply_history_cut(replies, bot_user_id=BOT, event_type=EVENT)) == [
        "10.500000",
        "11.000000",
    ]


@pytest.mark.parametrize(
    "reply",
    [
        # Someone else's message carrying the same event is not the bot's cut.
        _reply("2.1", PERSON, metadata=history_cut_metadata("2.0", event_type=EVENT)),
        # A cut another app recorded is that app's, not this one's.
        _reply("2.1", BOT, metadata=history_cut_metadata("2.0", event_type="other")),
        _reply("2.1", BOT, metadata={"event_type": "other", "event_payload": {}}),
        _reply("2.1", BOT, metadata={"event_type": EVENT}),
        _reply("2.1", BOT, metadata=history_cut_metadata("not-a-ts", event_type=EVENT)),
        _reply("2.1", BOT, metadata=history_cut_metadata("", event_type=EVENT)),
        _reply("2.1", BOT, metadata="not a dict"),
    ],
)
def test_metadata_that_is_not_a_cut_is_ignored(reply):
    replies = [_reply("1.1"), reply, _reply("3.1")]

    assert apply_history_cut(replies, bot_user_id=BOT, event_type=EVENT) == replies


def test_without_a_bot_id_no_cut_is_read():
    replies = [
        _reply("1.1"),
        _reply("2.1", BOT, metadata=history_cut_metadata("2.1", event_type=EVENT)),
    ]

    assert apply_history_cut(replies, bot_user_id=None, event_type=EVENT) == replies


# --- drop_older_turns ---------------------------------------------------------

# How many of the older turns the dropping tries drop in all, as the spec
# says: the Fibonacci numbers without the repeated 1.
SPEC_TOTALS = [1, 2, 3, 5, 8, 13, 21, 34, 55, 89, 144, 233, 377, 610]


def _thread(answers: tuple[int, ...], *, leading_bot_replies: int = 0) -> list[dict]:
    """A thread whose turn i is a question and `answers[i]` replies.

    Leading bot replies stand before the first question, as an app's own
    post can open a thread.
    """
    replies = [_reply(f"0.{k}", BOT) for k in range(1, leading_bot_replies + 1)]
    for i, count in enumerate(answers, start=1):
        replies.append(_reply(f"{i}.1"))
        replies.extend(_reply(f"{i}.{j + 2}", BOT) for j in range(count))
    return replies


def _turn_starts(replies: list[dict]) -> list[int]:
    """Where each turn opens: the first reply, and each reply not the bot's."""
    return [i for i, r in enumerate(replies) if i == 0 or r["user"] != BOT]


def _tries(replies: list[dict]) -> list[list[dict]]:
    """Every dropping try's result, until the tries say there is no more."""
    results = []
    for attempt in range(1, 50):
        result = drop_older_turns(replies, bot_user_id=BOT, attempt=attempt)
        if result is None:
            return results
        results.append(result)
    raise AssertionError("the tries never ended")


def _threads():
    for count in range(1, 9):
        for answers in product((0, 1, 2), repeat=min(count, 4)):
            padded = answers + (1,) * (count - len(answers))
            for leading in (0, 1):
                yield _thread(padded, leading_bot_replies=leading)


def test_every_try_keeps_the_newest_turn_whole_and_starts_on_a_turn():
    for replies in _threads():
        starts = _turn_starts(replies)
        newest = replies[starts[-1] :]
        for result in _tries(replies):
            assert result == replies[len(replies) - len(result) :]
            assert len(replies) - len(result) in starts
            assert result[-len(newest) :] == newest


def test_every_try_sends_less_than_the_one_before():
    for replies in _threads():
        lengths = [len(replies), *(len(r) for r in _tries(replies))]
        assert lengths == sorted(set(lengths), reverse=True), replies


def test_the_tries_drop_the_fibonacci_numbers_of_older_turns_in_all():
    for replies in _threads():
        older = len(_turn_starts(replies)) - 1
        dropped = [
            older - (len(_turn_starts(result)) - 1) for result in _tries(replies)
        ]
        expected = [min(older, total) for total in SPEC_TOTALS]
        # The tries go on until every older turn is gone, and no further.
        assert dropped == (expected[: expected.index(older) + 1] if older else [])


def test_a_conversation_of_one_turn_has_nothing_to_drop():
    assert _tries(_thread((1,))) == []
    # Replies before the first question make a turn of their own.
    assert _tries(_thread((), leading_bot_replies=2)) == []


def test_a_long_thread_is_down_to_its_newest_turn_in_a_few_tries():
    replies = _thread((1,) * 500)

    tries = _tries(replies)

    assert len(tries) == 14
    assert tries[-1] == replies[-2:]


def test_the_replies_are_not_changed():
    replies = _thread((1, 2, 0, 1), leading_bot_replies=1)
    original = deepcopy(replies)

    _tries(replies)

    assert replies == original
