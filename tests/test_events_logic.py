from __future__ import annotations

import pytest

from cobito._events_logic import (
    addressed_or_thread_to_ask,
    determine_thread_ts_to_reply,
    is_addressed_directly,
    is_own_post,
    is_post_from_bot,
    is_post_in_dm,
    is_post_mentioned,
    is_retried_request,
    thread_of,
)


@pytest.mark.parametrize(
    ("headers", "expected"),
    [
        ({}, False),
        ({"content-type": ["application/json"]}, False),
        ({"x-slack-retry-num": []}, False),
        # Over Socket Mode, the first delivery is numbered too.
        ({"x-slack-retry-num": ["0"]}, False),
        ({"x-slack-retry-num": ["1"]}, True),
        ({"x-slack-retry-num": ["3"]}, True),
        ({"x-slack-retry-num": ["10"], "content-type": ["application/json"]}, True),
    ],
)
def test_is_retried_request(headers: dict[str, list[str]], expected: bool):
    assert is_retried_request(headers) is expected


@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        ({"user": "U_BOT", "bot_id": "B1"}, True),
        ({"bot_id": "B2", "subtype": "bot_message"}, True),
        ({"user": "U1"}, False),
        ({"user": "U1", "bot_id": None}, False),
        ({}, False),
    ],
)
def test_is_post_from_bot(payload: dict, expected: bool):
    assert is_post_from_bot(payload) is expected


@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        ({"channel_type": "im"}, True),
        # A DM of several people is none with the bot.
        ({"channel_type": "mpim"}, False),
        ({"channel_type": "channel"}, False),
        ({}, False),
    ],
)
def test_is_post_in_dm(payload: dict, expected: bool):
    assert is_post_in_dm(payload) is expected


@pytest.mark.parametrize(
    ("bot_user_id", "post", "expected"),
    [
        ("U_BOT", {"text": "<@U_BOT>"}, True),
        ("U_BOT", {"text": "hello <@U_BOT>, <@U1>"}, True),
        ("U_BOT", {"text": "hello @U_BOT"}, False),
        # Another user, whose ID starts as the bot's does.
        ("U_BOT", {"text": "<@U_BOT6> hello"}, False),
        ("U_BOT", {"text": "<@U_BO> hello"}, False),
        ("U_BOT", {"text": ""}, False),
        ("U_BOT", {"text": None}, False),
        ("U_BOT", {"text": 1}, False),
        ("U_BOT", {"text": ["<@U_BOT>"]}, False),
        ("U_BOT", {}, False),
        ("U_BOT", None, False),
        # A bot that does not know its own ID is not mentioned.
        (None, {"text": "<@U_BOT>"}, False),
        (None, None, False),
    ],
)
def test_is_post_mentioned(bot_user_id: str | None, post: dict | None, expected: bool):
    assert is_post_mentioned(bot_user_id, post) is expected


@pytest.mark.parametrize(
    ("bot_user_id", "payload", "expected"),
    [
        ("U_BOT", {"text": "<@U_BOT> hi", "channel_type": "channel"}, True),
        ("U_BOT", {"text": "hi", "channel_type": "im"}, True),
        ("U_BOT", {"text": "<@U_BOT> hi", "channel_type": "im"}, True),
        ("U_BOT", {"text": "hi", "channel_type": "channel"}, False),
        ("U_BOT", {"text": "hi", "channel_type": "mpim"}, False),
        (None, {"text": "<@U_BOT> hi", "channel_type": "channel"}, False),
        (None, {"text": "hi", "channel_type": "im"}, True),
    ],
)
def test_is_addressed_directly(bot_user_id: str | None, payload: dict, expected: bool):
    assert is_addressed_directly(bot_user_id, payload) is expected


@pytest.mark.parametrize(
    ("bot_user_id", "post", "expected"),
    [
        ("U_BOT", {"user": "U_BOT", "bot_id": "B1"}, True),
        ("U_BOT", {"user": "U_BOT"}, True),
        ("U_BOT", {"user": "U1", "bot_id": "B1"}, False),
        ("U_BOT", {"user": "U1"}, False),
        ("U_BOT", {"bot_id": "B1"}, False),
        ("U_BOT", None, False),
        # A bot that does not know its own ID recognizes nothing as its own.
        (None, {"user": "U_BOT"}, False),
        (None, {"bot_id": "B1"}, False),
        (None, None, False),
    ],
)
def test_is_own_post(bot_user_id: str | None, post: dict | None, expected: bool):
    assert is_own_post(bot_user_id, post) is expected


@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        ({"ts": "2.2", "thread_ts": "1.1"}, "1.1"),
        # The parent of a thread.
        ({"ts": "2.2", "thread_ts": "2.2"}, "2.2"),
        ({"thread_ts": "1.1"}, "1.1"),
        # A post outside a thread starts one, in a DM as well.
        ({"ts": "2.2"}, "2.2"),
        ({"ts": "2.2", "channel_type": "im"}, "2.2"),
        ({"ts": "2.2", "thread_ts": None}, "2.2"),
        ({"ts": "2.2", "thread_ts": 1.1}, "2.2"),
        ({"ts": "2.2", "thread_ts": ["1.1"]}, "2.2"),
        # Nowhere to reply.
        ({}, None),
        ({"ts": None}, None),
        ({"ts": 2.2, "thread_ts": 1.1}, None),
        ({"ts": ["2.2"]}, None),
    ],
)
def test_determine_thread_ts_to_reply(payload: dict, expected: str | None):
    assert determine_thread_ts_to_reply(payload) == expected


@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        ({"ts": "2.0", "thread_ts": "1.0"}, "1.0"),
        ({"ts": "2.0"}, None),
        ({"ts": "2.0", "thread_ts": None}, None),
        ({"ts": "2.0", "thread_ts": 1.0}, None),
        ({"ts": "2.0", "thread_ts": {}}, None),
    ],
)
def test_thread_of(payload: dict, expected: str | None):
    assert thread_of(payload) == expected


@pytest.mark.parametrize(
    ("bot_user_id", "payload", "expected"),
    [
        ("U_BOT", {"text": "<@U_BOT> hi", "ts": "2.2"}, True),
        # A post that says so itself needs no look at its thread.
        ("U_BOT", {"text": "<@U_BOT> hi", "ts": "2.2", "thread_ts": "1.1"}, True),
        (
            "U_BOT",
            {"channel_type": "im", "text": "hi", "ts": "2.2", "thread_ts": "1.1"},
            True,
        ),
        ("U_BOT", {"text": "hi", "ts": "2.2", "thread_ts": "1.1"}, "1.1"),
        (None, {"text": "<@U_BOT> hi", "ts": "2.2", "thread_ts": "1.1"}, "1.1"),
        ("U_BOT", {"text": "hi", "ts": "2.2"}, False),
        ("U_BOT", {"text": "hi", "ts": "2.2", "thread_ts": None}, False),
        ("U_BOT", {"text": "hi", "ts": "2.2", "thread_ts": 1.1}, False),
        (None, {}, False),
    ],
)
def test_addressed_or_thread_to_ask(
    bot_user_id: str | None, payload: dict, expected: bool | str
):
    assert addressed_or_thread_to_ask(bot_user_id, payload) == expected
