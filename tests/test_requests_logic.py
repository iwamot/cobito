from __future__ import annotations

import json
from copy import deepcopy
from itertools import product

import pytest

from cobito._replies_logic import OPENING_METADATA
from cobito._requests_logic import (
    NotARequestError,
    QueuedRequest,
    _optional_string,
    _string,
    add_request,
    opening_text,
    parse_queued_request,
    thread_of_answer,
)

BOT = "UBOT00001"
_MISSING = object()

# What a field can be sent as, JSON's other kinds of value among them.
VALUES = ("", "hi", "二行\n目", _MISSING, None, 1796208575.627849, True, ["hi"], {})


def test_a_body_is_read_whole_exactly_when_its_fields_are_strings():
    for channel, prompt, slack_message, thread_ts in product(VALUES, repeat=4):
        fields = {
            "channel": channel,
            "prompt": prompt,
            "slack_message": slack_message,
            "thread_ts": thread_ts,
            # A user included: a request is nobody's, whoever it names.
            "user": "U1",
            "priority": 3,
        }
        body = json.dumps({k: v for k, v in fields.items() if v is not _MISSING})
        required = [channel, prompt]
        optional = [
            None if value is _MISSING else value for value in (slack_message, thread_ts)
        ]
        if all(isinstance(v, str) for v in required) and all(
            v is None or isinstance(v, str) for v in optional
        ):
            request = parse_queued_request(body)
            assert [request.channel, request.prompt] == required
            assert [request.slack_message, request.thread_ts] == optional
        else:
            with pytest.raises(NotARequestError):
                parse_queued_request(body)


def test_a_body_that_is_not_an_object_is_refused():
    for body in ("", "not json", "{", "null", "1", '"hi"', '["C1", "hi"]', "[]"):
        with pytest.raises(NotARequestError):
            parse_queued_request(body)


def test_the_opening_post_reads_the_slack_message_or_else_the_prompt():
    for prompt, slack_message in product(
        ("hi", "Line one\n\nLine two"), (None, "", "**Issues**, as *asked*")
    ):
        request = QueuedRequest("C1", prompt, slack_message)
        assert opening_text(request) == (slack_message if slack_message else prompt)


def test_an_answer_goes_in_the_thread_named_or_in_the_openings_own():
    for named in (None, "1.0"):
        request = QueuedRequest(channel="C1", prompt="Hi", thread_ts=named)
        assert thread_of_answer(request, "2.0") == (named or "2.0")


def test_a_request_ends_the_conversation_and_its_posted_prompt_gives_way():
    person = {"user": "U0AAA", "text": "hello"}
    answer = {"user": BOT, "text": "answer"}
    opening = {"user": BOT, "text": "posted", "metadata": OPENING_METADATA}
    for count in range(1, 6):
        for kinds in product((person, answer, opening), repeat=count):
            for slack_message in ("posted", "", None):
                replies = [{**kind, "ts": f"{n}.0"} for n, kind in enumerate(kinds)]
                before = deepcopy(replies)

                *kept, asked = add_request(
                    replies,
                    QueuedRequest("C1", "Do it.", slack_message),
                    bot_user_id=BOT,
                )

                assert replies == before
                assert asked == {"text": "Do it.", "ts": replies[-1]["ts"]}
                gone = [reply for reply in replies if reply not in kept]
                openings = [r for r in replies if r.get("metadata")]
                # An opening that says something else than the prompt stays,
                # and so do those of earlier requests.
                assert gone == ([] if slack_message else openings[-1:])
                assert kept == [reply for reply in replies if reply not in gone]


def test_a_field_is_the_string_it_is_sent_as_or_is_refused_by_name():
    for key, value in product(("channel", "prompt"), VALUES):
        data = {} if value is _MISSING else {key: value}
        data["other"] = "elsewhere"
        for read, may_be_absent in ((_string, False), (_optional_string, True)):
            if isinstance(value, str):
                assert read(data, key) is value
            elif may_be_absent and value in (_MISSING, None):
                assert read(data, key) is None
            else:
                with pytest.raises(NotARequestError, match=f"`{key}`"):
                    read(data, key)
