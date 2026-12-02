from __future__ import annotations

import json

import pytest

from cobito._requests_logic import (
    NotARequestError,
    QueuedRequest,
    opening_text,
    parse_queued_request,
)


def test_a_full_request_is_read_whole():
    body = json.dumps(
        {
            "channel": "C1",
            "text": "Summarize yesterday's issues.",
            "title": "Yesterday's issues",
            "user": "U1",
            "thread_ts": "1796208575.627849",
        }
    )

    assert parse_queued_request(body) == QueuedRequest(
        channel="C1",
        text="Summarize yesterday's issues.",
        title="Yesterday's issues",
        user="U1",
        thread_ts="1796208575.627849",
    )


def test_a_request_needs_only_a_channel_and_text():
    body = json.dumps({"channel": "C1", "text": "hi"})

    assert parse_queued_request(body) == QueuedRequest(channel="C1", text="hi")


def test_optional_fields_sent_as_null_are_absent():
    body = json.dumps(
        {"channel": "C1", "text": "hi", "title": None, "user": None, "thread_ts": None}
    )

    assert parse_queued_request(body) == QueuedRequest(channel="C1", text="hi")


def test_keys_a_request_does_not_have_are_left_alone():
    body = json.dumps({"channel": "C1", "text": "hi", "priority": 3})

    assert parse_queued_request(body) == QueuedRequest(channel="C1", text="hi")


@pytest.mark.parametrize(
    "body",
    [
        "not json",
        json.dumps(["C1", "hi"]),
        json.dumps("hi"),
        json.dumps({"text": "hi"}),
        json.dumps({"channel": "C1"}),
        json.dumps({"channel": 1, "text": "hi"}),
        json.dumps({"channel": "C1", "text": ["hi"]}),
        json.dumps({"channel": "C1", "text": "hi", "title": 1}),
        json.dumps({"channel": "C1", "text": "hi", "user": {"id": "U1"}}),
        json.dumps({"channel": "C1", "text": "hi", "thread_ts": 1796208575.627849}),
    ],
)
def test_a_body_that_is_not_a_request_is_refused(body):
    with pytest.raises(NotARequestError):
        parse_queued_request(body)


@pytest.mark.parametrize(
    "request_, expected",
    [
        # A title is the heading, in bold.
        (QueuedRequest(channel="C1", text="Do it.", title="Issues"), "**Issues**"),
        # Without one, the text as it came, lines and all, unbolded.
        (
            QueuedRequest(channel="C1", text="Line one\n\nLine two"),
            "Line one\n\nLine two",
        ),
        # An empty title is no title.
        (QueuedRequest(channel="C1", text="Do it.", title=""), "Do it."),
    ],
)
def test_the_opening_post_reads_the_title_or_else_the_text(request_, expected):
    assert opening_text(request_) == expected
