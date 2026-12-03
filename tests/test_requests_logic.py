from __future__ import annotations

import json
from copy import deepcopy

import pytest

from cobito._requests_logic import (
    NotARequestError,
    QueuedRequest,
    add_request,
    opening_text,
    parse_queued_request,
)
from cobito._thread_logic import OPENING_METADATA

BOT = "UBOT00001"


def test_a_full_request_is_read_whole():
    body = json.dumps(
        {
            "channel": "C1",
            "prompt": "Summarize yesterday's issues.",
            "slack_message": "Yesterday's issues",
            "thread_ts": "1796208575.627849",
        }
    )

    assert parse_queued_request(body) == QueuedRequest(
        channel="C1",
        prompt="Summarize yesterday's issues.",
        slack_message="Yesterday's issues",
        thread_ts="1796208575.627849",
    )


def test_a_request_needs_only_a_channel_and_a_prompt():
    body = json.dumps({"channel": "C1", "prompt": "hi"})

    assert parse_queued_request(body) == QueuedRequest(channel="C1", prompt="hi")


def test_optional_fields_sent_as_null_are_absent():
    body = json.dumps(
        {"channel": "C1", "prompt": "hi", "slack_message": None, "thread_ts": None}
    )

    assert parse_queued_request(body) == QueuedRequest(channel="C1", prompt="hi")


def test_keys_a_request_does_not_have_are_left_alone():
    # A user included: a request is nobody's, whoever it names.
    body = json.dumps({"channel": "C1", "prompt": "hi", "priority": 3, "user": "U1"})

    assert parse_queued_request(body) == QueuedRequest(channel="C1", prompt="hi")


@pytest.mark.parametrize(
    "body",
    [
        "not json",
        json.dumps(["C1", "hi"]),
        json.dumps("hi"),
        json.dumps({"prompt": "hi"}),
        json.dumps({"channel": "C1"}),
        # The body requests had before they told the prompt from the post.
        json.dumps({"channel": "C1", "text": "hi", "title": "Hi"}),
        json.dumps({"channel": 1, "prompt": "hi"}),
        json.dumps({"channel": "C1", "prompt": ["hi"]}),
        json.dumps({"channel": "C1", "prompt": "hi", "slack_message": 1}),
        json.dumps({"channel": "C1", "prompt": "hi", "thread_ts": 1796208575.627849}),
    ],
)
def test_a_body_that_is_not_a_request_is_refused(body):
    with pytest.raises(NotARequestError):
        parse_queued_request(body)


@pytest.mark.parametrize(
    "slack_message, expected",
    [
        ("**Issues**, as *asked*", "**Issues**, as *asked*"),
        # Without one, the prompt as it came, lines and all.
        (None, "Line one\n\nLine two"),
        ("", "Line one\n\nLine two"),
    ],
)
def test_the_opening_post_reads_the_slack_message_or_else_the_prompt(
    slack_message, expected
):
    request = QueuedRequest("C1", "Line one\n\nLine two", slack_message)

    assert opening_text(request) == expected


PERSONS = {"user": "U0AAA", "text": "hello", "ts": "1.0"}
OPENING = {"user": BOT, "text": "posted", "ts": "2.0", "metadata": OPENING_METADATA}


@pytest.mark.parametrize(
    "replies, slack_message, expected",
    [
        # The message the thread shows, and then what the agent is asked.
        ([OPENING], "posted", ["posted", "Do it."]),
        ([PERSONS, OPENING], "posted", ["hello", "posted", "Do it."]),
        # A posted prompt gives way to the prompt itself.
        ([OPENING], None, ["Do it."]),
        ([PERSONS, OPENING], None, ["hello", "Do it."]),
        # An earlier request's opening stays.
        ([OPENING, PERSONS, OPENING], "", ["posted", "hello", "Do it."]),
        # Someone wrote before the thread was read.
        ([OPENING, PERSONS], None, ["hello", "Do it."]),
        ([OPENING, PERSONS], "posted", ["posted", "hello", "Do it."]),
    ],
)
def test_a_request_ends_the_conversation(replies, slack_message, expected):
    before = deepcopy(replies)

    result = add_request(
        replies, QueuedRequest("C1", "Do it.", slack_message), bot_user_id=BOT
    )

    assert [reply["text"] for reply in result] == expected
    assert result[-1] == {"text": "Do it.", "ts": replies[-1]["ts"]}
    assert replies == before
