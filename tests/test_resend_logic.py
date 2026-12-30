from __future__ import annotations

import pytest

from cobito._resend_logic import (
    _is_ts,
    _latest_cut,
    _possible_starts,
    _ts_in,
    _ts_key,
    apply_history_cut,
    drop_older_replies,
    history_cut_metadata,
    try_after_failure,
)

BOT = "UBOT000001"
EVENT = "app_history"


def _person(ts: str) -> dict:
    return {"ts": ts, "user": "UPERSON001", "text": ts}


def _bot(ts: str, metadata: object = None) -> dict:
    return {"ts": ts, "user": BOT, "text": ts, "metadata": metadata}


def _cut(oldest_ts: object, event_type: str = EVENT) -> dict:
    return {"event_type": event_type, "event_payload": {"oldest_ts": oldest_ts}}


OPENING = {"event_type": "cobito_opening", "event_payload": {}}


@pytest.mark.parametrize(
    ("oldest_ts", "event_type", "expected"),
    [
        # As Slack takes metadata.
        (
            "1796208575.627849",
            "app_history",
            {
                "event_type": "app_history",
                "event_payload": {"oldest_ts": "1796208575.627849"},
            },
        ),
        (
            "8.500000",
            "other",
            {"event_type": "other", "event_payload": {"oldest_ts": "8.500000"}},
        ),
    ],
)
def test_history_cut_metadata(oldest_ts: str, event_type: str, expected: dict):
    assert history_cut_metadata(oldest_ts, event_type=event_type) == expected


# Read as text, "10.500000" would come before "8.500000" and "9.500000".
AT_8 = _person("8.500000")
AT_9 = _person("9.500000")
AT_10 = _person("10.500000")
AT_11 = _person("11.500000")
BOT_AT_9 = _bot("9.500000")
BOT_AT_10_CUT_8 = _bot("10.500000", _cut("8.500000"))
BOT_AT_10_CUT_9 = _bot("10.500000", _cut("9.500000"))
BOT_AT_11_CUT_9 = _bot("11.500000", _cut("9.500000"))
BOT_AT_11_CUT_10 = _bot("11.500000", _cut("10.500000"))
BOT_AT_11_CUT_11 = _bot("11.500000", _cut("11.500000"))
BOT_AT_12 = _bot("12.500000")
AT_11_CUT_10 = {**AT_11, "metadata": _cut("10.500000")}


@pytest.mark.parametrize(
    ("replies", "bot_user_id", "expected"),
    [
        ([AT_8, AT_9, BOT_AT_10_CUT_9, AT_11], BOT, [AT_9, BOT_AT_10_CUT_9, AT_11]),
        ([AT_8, AT_9, AT_10, BOT_AT_11_CUT_10], BOT, [AT_10, BOT_AT_11_CUT_10]),
        (
            [AT_8, AT_9, BOT_AT_10_CUT_8, AT_11],
            BOT,
            [AT_8, AT_9, BOT_AT_10_CUT_8, AT_11],
        ),
        # The newest cut decides.
        (
            [AT_8, AT_9, BOT_AT_10_CUT_8, BOT_AT_11_CUT_9],
            BOT,
            [AT_9, BOT_AT_10_CUT_8, BOT_AT_11_CUT_9],
        ),
        ([AT_8, BOT_AT_10_CUT_9, AT_11, BOT_AT_12], BOT, [AT_11, BOT_AT_12]),
        # The bot's replies that would open the conversation go too, but for the
        # newest.
        ([AT_8, BOT_AT_9, BOT_AT_10_CUT_9, AT_11], BOT, [AT_11]),
        ([AT_8, AT_9, AT_10, BOT_AT_11_CUT_11], BOT, [BOT_AT_11_CUT_11]),
        # A timestamp is a time, however many digits it is written with.
        (
            [AT_8, AT_9, _bot("10.500000", _cut("9.5"))],
            BOT,
            [AT_9, _bot("10.500000", _cut("9.5"))],
        ),
        # A conversation never cut is whole.
        ([AT_8, BOT_AT_9, AT_10], BOT, [AT_8, BOT_AT_9, AT_10]),
        ([], BOT, []),
        # A cut is the bot's to record, under the app's own event type.
        ([AT_8, AT_9, AT_10, AT_11_CUT_10], BOT, [AT_8, AT_9, AT_10, AT_11_CUT_10]),
        (
            [AT_8, AT_9, BOT_AT_10_CUT_9, AT_11_CUT_10],
            BOT,
            [AT_9, BOT_AT_10_CUT_9, AT_11_CUT_10],
        ),
        (
            [AT_8, AT_9, _bot("10.5", _cut("9.5", "other"))],
            BOT,
            [AT_8, AT_9, _bot("10.5", _cut("9.5", "other"))],
        ),
        ([AT_8, AT_9, BOT_AT_10_CUT_9], None, [AT_8, AT_9, BOT_AT_10_CUT_9]),
        # A reply that says no time is not kept past a cut.
        (
            [
                AT_8,
                {"user": "U1", "text": "x"},
                {"user": "U1", "text": "x", "ts": None},
                AT_9,
                {"user": "U1", "text": "x", "ts": 9.6},
                {"user": "U1", "text": "x", "ts": ""},
                BOT_AT_10_CUT_9,
                {"user": "U1", "text": "x", "ts": "later"},
                {"user": "U1", "text": "x", "ts": "9" * 5000},
            ],
            BOT,
            [AT_9, BOT_AT_10_CUT_9],
        ),
    ],
)
def test_apply_history_cut(
    replies: list[dict], bot_user_id: str | None, expected: list[dict]
):
    kept = apply_history_cut(replies, bot_user_id=bot_user_id, event_type=EVENT)

    assert kept == expected


@pytest.mark.parametrize(
    ("replies", "bot_user_id", "expected"),
    [
        ([_bot("4.0", _cut("3.000000"))], BOT, (3, 0)),
        ([_bot("4.0", _cut("3.0")), _bot("8.0", _cut("7.0"))], BOT, (7, 0)),
        ([_bot("4.0", _cut("7.0")), _bot("8.0", _cut("3.0"))], BOT, (3, 0)),
        ([_bot("4.0", _cut("3.0")), _person("5.0"), _bot("6.0")], BOT, (3, 0)),
        # A person's, and any without a bot ID, is none.
        ([{**_person("4.0"), "metadata": _cut("3.0")}], BOT, None),
        ([_bot("4.0", _cut("3.0"))], None, None),
        # What is no cut of this app's leaves the one before it.
        ([_bot("4.0", _cut("3.0")), _bot("8.0", {})], BOT, (3, 0)),
        ([_bot("4.0", _cut("3.0")), _bot("8.0", "not a dict")], BOT, (3, 0)),
        ([_bot("4.0", _cut("3.0")), _bot("8.0", OPENING)], BOT, (3, 0)),
        ([_bot("4.0", _cut("3.0")), _bot("8.0", _cut("7.0", "other"))], BOT, (3, 0)),
        ([_bot("4.0", _cut("3.0")), _bot("8.0", {"event_type": EVENT})], BOT, (3, 0)),
        (
            [
                _bot("4.0", _cut("3.0")),
                _bot("8.0", {"event_type": EVENT, "event_payload": "x"}),
            ],
            BOT,
            (3, 0),
        ),
        (
            [
                _bot("4.0", _cut("3.0")),
                _bot("8.0", {"event_type": EVENT, "event_payload": {}}),
            ],
            BOT,
            (3, 0),
        ),
        ([_bot("4.0", _cut("3.0")), _bot("8.0", _cut(7.5))], BOT, (3, 0)),
        ([_bot("4.0", _cut("3.0")), _bot("8.0", _cut("not-a-ts"))], BOT, (3, 0)),
        ([_bot("4.0", _cut("3.0")), _bot("8.0", _cut(""))], BOT, (3, 0)),
        ([_bot("4.0")], BOT, None),
        ([], BOT, None),
    ],
)
def test_latest_cut(
    replies: list[dict], bot_user_id: str | None, expected: tuple[int, int] | None
):
    assert _latest_cut(replies, bot_user_id, EVENT) == expected


@pytest.mark.parametrize(
    ("data", "expected"),
    [
        ({"ts": "8.500000"}, (8, 500_000)),
        ({"ts": "9"}, (9, 0)),
        ({}, None),
        ({"ts": None}, None),
        ({"ts": 8.5}, None),
        ({"ts": ["8.5"]}, None),
        ({"ts": ""}, None),
        ({"ts": "8."}, None),
        ({"ts": "x"}, None),
    ],
)
def test_ts_in(data: dict, expected: tuple[int, int] | None):
    assert _ts_in(data, "ts") == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("1796208575.627849", True),
        ("1796208575", True),
        ("0.0", True),
        ("0", True),
        ("9" * 20, True),
        # Longer than any time there is.
        ("9" * 21, False),
        pytest.param("9" * 5000, False, id="more digits than Python reads"),
        ("", False),
        ("9.", False),
        (".5", False),
        (".", False),
        ("9.5.1", False),
        ("-9.5", False),
        ("9. 5", False),
        ("9.5\n", False),
        # As a link to a message has it.
        ("p1796208575627849", False),
        # Digits that are not ASCII.
        ("9.²", False),
        ("１9.5", False),
        ("9．5", False),
    ],
)
def test_is_ts(value: str, expected: bool):
    assert _is_ts(value) is expected


@pytest.mark.parametrize(
    ("ts", "expected"),
    [
        ("1796208575.627849", (1_796_208_575, 627_849)),
        ("0", (0, 0)),
        ("9", (9, 0)),
        ("9.000000", (9, 0)),
        # The fraction is one, however many digits it is written with.
        ("8.5", (8, 500_000)),
        ("8.500000", (8, 500_000)),
        ("8.500001", (8, 500_001)),
        ("9.05", (9, 50_000)),
        ("10.5", (10, 500_000)),
        ("", None),
        ("8.", None),
        ("-8.5", None),
        ("8.²", None),
        ("１", None),
        pytest.param("9" * 5000, None, id="more digits than Python reads"),
    ],
)
def test_ts_key(ts: str, expected: tuple[int, int] | None):
    assert _ts_key(ts) == expected


P1 = _person("1.0")
P2 = _person("2.0")
P3 = _person("3.0")
P4 = _person("4.0")
P5 = _person("5.0")
P6 = _person("6.0")
P7 = _person("7.0")
P8 = _person("8.0")
P9 = _person("9.0")
NINE = [P1, P2, P3, P4, P5, P6, P7, P8, P9]
B1 = _bot("1.0")
B2 = _bot("2.0")
B3 = _bot("3.0")
B4 = _bot("4.0")
B5 = _bot("5.0")
O1 = _bot("1.0", OPENING)
O2 = _bot("2.0", OPENING)
O3 = _bot("3.0", OPENING)


@pytest.mark.parametrize(
    ("replies", "attempt", "expected"),
    [
        # The Fibonacci numbers in all, without the repeated 1.
        (NINE, 1, [P2, P3, P4, P5, P6, P7, P8, P9]),
        (NINE, 2, [P3, P4, P5, P6, P7, P8, P9]),
        (NINE, 3, [P4, P5, P6, P7, P8, P9]),
        (NINE, 4, [P6, P7, P8, P9]),
        (NINE, 5, [P9]),
        (NINE, 6, None),
        ([P1] * 1000, 6, [P1] * (1000 - 13)),
        ([P1] * 1000, 15, [P1] * (1000 - 987)),
        # The newest is kept where the number would go past it.
        ([P1] * 1000, 16, [P1]),
        ([P1] * 1000, 17, None),
        ([P1, P2, P3, P4, P5], 4, [P5]),
        ([P1, P2, P3, P4, P5], 5, None),
        # The bot's replies that come next are dropped too, and a number that
        # comes to the same conversation is passed over.
        ([P1, B2, P3, B4, P5], 1, [P3, B4, P5]),
        ([P1, B2, P3, B4, P5], 2, [P5]),
        ([P1, B2, P3, B4, P5], 3, None),
        ([P1, B2, B3, B4, P5, P6], 1, [P5, P6]),
        ([P1, B2, B3, B4, P5, P6], 2, [P6]),
        ([B1, P2], 1, [P2]),
        # Those after what is asked stay.
        ([P1, B2, B3, P4, B5], 1, [P4, B5]),
        ([P1, B2, B3, P4, B5], 2, None),
        # An opening is no reply of the bot's.
        ([P1, O2, P3], 1, [O2, P3]),
        ([P1, O2, P3], 2, [P3]),
        ([O1, B2, O3, B4], 1, [O3, B4]),
        ([O1, B2, O3, B4], 2, None),
        # But one posted after a person's is not what is being answered.
        ([P1, P2, O3], 1, [P2, O3]),
        ([P1, P2, O3], 2, None),
        ([P1, B2, O3], 1, None),
        # Nothing can go.
        ([P1], 1, None),
        ([P1, B2], 1, None),
        ([B1, B2], 1, None),
        ([], 1, None),
    ],
)
def test_drop_older_replies(
    replies: list[dict], attempt: int, expected: list[dict] | None
):
    assert drop_older_replies(replies, bot_user_id=BOT, attempt=attempt) == expected


@pytest.mark.parametrize(
    ("replies", "expected"),
    [
        ([P1, P2, P3], [1, 2]),
        ([P1, B2, P3, B4, P5], [2, 4]),
        ([P1, B2, B3, P4, B5], [3]),
        ([P1, O2, P3], [1, 2]),
        # Without a person's reply, up to the last opening.
        ([O1, O2, B3], [1]),
        # An opening after a person's is not what is being answered.
        ([P1, P2, O3], [1]),
        ([P1, O2], []),
        ([P1, B2], []),
        ([B1, B2], []),
        ([P1], []),
        ([], []),
    ],
)
def test_possible_starts(replies: list[dict], expected: list[int]):
    assert _possible_starts(replies, BOT) == expected


NO_TS = {"user": "U1", "text": "x"}
NO_TS_BUT_NONE = {"user": "U1", "text": "x", "ts": None}
NO_TS_BUT_A_NUMBER = {"user": "U1", "text": "x", "ts": 2.0}


@pytest.mark.parametrize(
    ("replies", "failed", "arrived", "resendable", "expected"),
    [
        # Whole once more, in case the failure passes.
        ([P1, P2, B3, P4], 1, False, True, ([P1, P2, B3, P4], None)),
        ([P1], 1, False, True, ([P1], None)),
        # Then shorter, recording the reply it opens on.
        ([P1, P2, B3, P4], 2, False, True, ([P2, B3, P4], _cut("2.0"))),
        ([P1, P2, B3, P4], 3, False, True, ([P4], _cut("4.0"))),
        ([P1, O2, P3], 2, False, True, ([O2, P3], _cut("2.0"))),
        # Until there is nothing more to drop.
        ([P1, P2, B3, P4], 4, False, True, None),
        ([P1], 2, False, True, None),
        # One that opens on a reply without a time records no cut.
        ([P1, NO_TS], 2, False, True, ([NO_TS], None)),
        ([P1, NO_TS_BUT_NONE], 2, False, True, ([NO_TS_BUT_NONE], None)),
        ([P1, NO_TS_BUT_A_NUMBER], 2, False, True, ([NO_TS_BUT_A_NUMBER], None)),
        # Not once the reply has started, nor when it is not worth it.
        ([P1, P2], 1, True, True, None),
        ([P1, P2], 2, True, True, None),
        ([P1, P2], 1, False, False, None),
        ([P1, P2], 2, False, False, None),
        ([P1, P2], 1, True, False, None),
    ],
)
def test_try_after_failure(
    replies: list[dict],
    failed: int,
    arrived: bool,
    resendable: bool,
    expected: tuple[list[dict], dict | None] | None,
):
    following = try_after_failure(
        replies,
        failed=failed,
        arrived=arrived,
        resendable=resendable,
        bot_user_id=BOT,
        event_type=EVENT,
    )

    assert following == expected
