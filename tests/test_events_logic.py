from __future__ import annotations

from copy import deepcopy

import pytest

from cobito._events_logic import (
    build_reply_from_post,
    determine_thread_ts_to_reply,
    is_own_post,
    is_post_from_bot,
    is_post_in_dm,
    is_post_mentioned,
    is_retried_request,
)


@pytest.mark.parametrize(
    "payload, expected",
    [
        ({"bot_id": "B123456"}, True),
        ({"bot_id": ""}, True),
        ({"bot_id": None}, False),
        ({}, False),
    ],
)
def test_is_post_from_bot(payload, expected):
    result = is_post_from_bot(payload)

    assert result == expected


@pytest.mark.parametrize(
    "payload, expected",
    [
        ({"channel_type": "im"}, True),
        ({"channel_type": "channel"}, False),
        ({"channel_type": None}, False),
        ({}, False),
    ],
)
def test_is_post_in_dm(payload, expected):
    result = is_post_in_dm(payload)

    assert result == expected


@pytest.mark.parametrize(
    "bot_user_id, post, expected",
    [
        ("U12345", {"text": "Hello <@U12345>"}, True),
        ("U12345", {"text": "No mention here"}, False),
        ("U12345", {"text": ""}, False),
        ("U12345", {}, False),
        ("U12345", None, False),
        (None, {"text": "Hello <@U12345>"}, False),
    ],
)
def test_is_post_mentioned(bot_user_id, post, expected):
    result = is_post_mentioned(bot_user_id, post)

    assert result == expected


@pytest.mark.parametrize(
    "bot_user_id, post, expected",
    [
        # A post the bot made, as conversations.history returns it.
        ("U12345", {"user": "U12345", "bot_id": "B1", "text": "Today"}, True),
        # Another app's bot, and a person: not the bot's own.
        ("U12345", {"user": "U99999", "bot_id": "B2", "text": "Today"}, False),
        ("U12345", {"user": "U67890", "text": "Today"}, False),
        # A legacy bot message carries no user at all.
        ("U12345", {"bot_id": "B1", "subtype": "bot_message"}, False),
        ("U12345", None, False),
        # Without its own ID the bot cannot tell, even from a post with no user.
        (None, {"bot_id": "B1", "subtype": "bot_message"}, False),
        (None, {"user": "U12345"}, False),
    ],
)
def test_is_own_post(bot_user_id, post, expected):
    result = is_own_post(bot_user_id, post)

    assert result == expected


@pytest.mark.parametrize(
    "payload, expected",
    [
        (
            {"thread_ts": "123.456", "ts": "999.999", "channel_type": "channel"},
            "123.456",
        ),
        ({"ts": "789.789", "channel_type": "channel"}, "789.789"),
        (
            {"thread_ts": "123.456", "ts": "999.999", "channel_type": "im"},
            "123.456",
        ),
        # A DM post outside a thread starts a new conversation under its own
        # timestamp (one thread = one conversation, in channels and DMs alike).
        ({"ts": "789.789", "channel_type": "im"}, "789.789"),
    ],
)
def test_determine_thread_ts_to_reply(payload, expected):
    result = determine_thread_ts_to_reply(payload)

    assert result == expected


def test_a_post_outside_a_thread_becomes_the_reply_that_opens_it():
    payload = {
        "type": "message",
        "ts": "1.1",
        "text": "<@UBOT> hi",
        "blocks": [{"type": "rich_text", "elements": []}],
        "attachments": [{"text": "forwarded"}],
        "files": [{"id": "F1"}],
        "bot_id": None,
        "channel_type": "channel",
    }
    original = deepcopy(payload)

    assert build_reply_from_post(payload, "U0AAA") == {
        "text": "<@UBOT> hi",
        "blocks": [{"type": "rich_text", "elements": []}],
        "attachments": [{"text": "forwarded"}],
        "user": "U0AAA",
        "bot_id": None,
        "files": [{"id": "F1"}],
    }
    assert payload == original


def test_what_a_post_leaves_out_reads_as_none():
    assert build_reply_from_post({"text": "hi"}, "U0AAA") == {
        "text": "hi",
        "blocks": None,
        "attachments": None,
        "user": "U0AAA",
        "bot_id": None,
        "files": None,
    }


@pytest.mark.parametrize(
    "headers, expected",
    [
        ({"x-slack-retry-num": ["1"]}, True),
        ({"x-slack-retry-num": ["2"], "x-slack-retry-reason": ["http_timeout"]}, True),
        # Socket Mode mirrors the envelope's retry_attempt, 0 on the first
        # delivery — presence alone must not read as a redelivery.
        ({"x-slack-retry-num": ["0"]}, False),
        ({"x-slack-retry-num": []}, False),
        ({}, False),
        (
            {"x-slack-signature": ["v0=abc"], "content-type": ["application/json"]},
            False,
        ),
    ],
)
def test_is_retried_request(headers: dict[str, list[str]], expected: bool):
    assert is_retried_request(headers) is expected
