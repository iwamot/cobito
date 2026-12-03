from __future__ import annotations

from copy import deepcopy
from itertools import product

import pytest

from cobito._resend import (
    apply_history_cut,
    drop_older_replies,
    history_cut_metadata,
)
from cobito._thread_logic import OPENING_METADATA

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


@pytest.mark.parametrize("oldest", ["2.0", "3.0"])
def test_a_cut_at_the_bots_reply_starts_on_the_person_after_it(oldest):
    cut = history_cut_metadata(oldest, event_type=EVENT)
    replies = [
        _reply("1.0"),
        _reply("2.0", BOT),
        _reply("3.0", BOT, metadata=cut),
        _reply("4.0"),
    ]

    assert _ts(apply_history_cut(replies, bot_user_id=BOT, event_type=EVENT)) == ["4.0"]


# --- drop_older_replies -------------------------------------------------------

# How many of the older replies the dropping tries drop in all, as the spec
# says: the Fibonacci numbers without the repeated 1.
SPEC_TOTALS = [1, 2, 3, 5, 8, 13, 21, 34, 55, 89, 144, 233, 377, 610, 987, 1597]


def _tries(replies: list[dict]) -> list[list[dict]]:
    """Every dropping try's result, until the tries say there is no more."""
    results = []
    for attempt in range(1, 50):
        result = drop_older_replies(replies, bot_user_id=BOT, attempt=attempt)
        if result is None:
            return results
        results.append(result)
    raise AssertionError("the tries never ended")


def _threads():
    """Threads of 1 to 9 replies, with every order of who wrote them."""
    for count in range(1, 10):
        for authors in product((PERSON, BOT), repeat=count):
            yield [_reply(f"{i}.0", user) for i, user in enumerate(authors, 1)]


def test_every_try_sends_the_newest_replies_from_a_persons_on():
    for replies in _threads():
        for result in _tries(replies):
            assert result == replies[len(replies) - len(result) :]
            assert result[0]["user"] == PERSON


def test_every_try_sends_less_than_the_one_before():
    for replies in _threads():
        lengths = [len(replies), *(len(r) for r in _tries(replies))]
        assert lengths == sorted(set(lengths), reverse=True), replies


def test_the_tries_go_on_until_the_newest_person_opens_the_conversation():
    for replies in _threads():
        people = [i for i, r in enumerate(replies) if r["user"] == PERSON]
        tries = _tries(replies)
        if people and people[-1] > 0:
            assert tries[-1] == replies[people[-1] :]
        else:
            assert tries == []


def test_among_people_the_tries_drop_the_fibonacci_numbers_in_all():
    for count in range(1, 30):
        older = count - 1
        dropped = [
            count - len(result)
            for result in _tries([_reply(f"{i}.0") for i in range(count)])
        ]
        expected = [min(older, total) for total in SPEC_TOTALS]
        # The tries go on until every older reply is gone, and no further.
        assert dropped == (expected[: expected.index(older) + 1] if older else [])


@pytest.mark.parametrize(
    "authors, expected",
    [
        # Questions and answers: an answer goes with its question. Dropping 1
        # and then 2 comes to the same, so the next try drops 3, and so 4.
        (
            ["U1", "B1", "U2", "B2", "U3", "B3", "U4"],
            [["U2", "B2", "U3", "B3", "U4"], ["U3", "B3", "U4"], ["U4"]],
        ),
        # People talking among themselves before calling the bot.
        (
            ["U1", "U2", "U3", "B1", "U4"],
            [["U2", "U3", "B1", "U4"], ["U3", "B1", "U4"], ["U4"]],
        ),
        # An answer that came in several posts.
        (["U1", "B1", "B2", "B3", "U2"], [["U2"]]),
        # A newest reply of the bot's: the person's before it still opens.
        (["U1", "B1", "U2", "B2"], [["U2", "B2"]]),
    ],
)
def test_the_tries_on_threads_as_they_come(authors, expected):
    replies = [_reply(label, BOT if label[0] == "B" else PERSON) for label in authors]

    assert [_ts(r) for r in _tries(replies)] == expected


def test_an_opening_post_can_open_what_is_kept():
    opening = _reply("2.0", BOT, metadata=OPENING_METADATA)
    replies = [_reply("1.0"), opening, _reply("3.0", BOT), _reply("4.0")]

    assert [_ts(r) for r in _tries(replies)] == [["2.0", "3.0", "4.0"], ["4.0"]]


def test_openings_posted_after_what_is_asked_never_stand_alone():
    for count in range(1, 6):
        for authors in product((PERSON, BOT), repeat=count):
            asked = [_reply(f"{i}.0", user) for i, user in enumerate(authors, 1)]
            late = [
                _reply(f"{count + i}.0", BOT, metadata=OPENING_METADATA)
                for i in range(1, 3)
            ]
            if PERSON in authors:
                # The same tries, each with the openings behind it.
                assert _tries(asked + late) == [r + late for r in _tries(asked)]


def test_a_conversation_of_one_reply_has_nothing_to_drop():
    assert _tries([_reply("1.0")]) == []
    assert _tries([_reply("1.0", BOT)]) == []


def test_a_long_thread_is_down_to_its_newest_reply_in_a_few_tries():
    replies = [_reply(f"{i}.0") for i in range(1, 1001)]

    tries = _tries(replies)

    assert len(tries) == 16
    assert tries[-1] == replies[-1:]


def test_dropping_leaves_the_replies_alone():
    replies = [_reply(f"{i}.0") for i in range(1, 6)]
    before = deepcopy(replies)

    _tries(replies)

    assert replies == before
