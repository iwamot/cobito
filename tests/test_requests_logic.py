from __future__ import annotations

import pytest

from cobito._fields_logic import NoTimestampError
from cobito._requests_logic import (
    NotARequestError,
    QueuedRequest,
    _optional_string,
    _string,
    add_request,
    is_done_with,
    opening_text,
    parse_queued_request,
    thread_of_answer,
)


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ('{"channel": "C1", "prompt": "hi"}', QueuedRequest("C1", "hi", None, None)),
        (
            (
                '{"channel": "C1", "prompt": "hi", "slack_message": "二行\\n目",'
                ' "thread_ts": "1.0"}'
            ),
            QueuedRequest("C1", "hi", "二行\n目", "1.0"),
        ),
        (
            (
                '{"channel": "C1", "prompt": "hi", "slack_message": null,'
                ' "thread_ts": null}'
            ),
            QueuedRequest("C1", "hi", None, None),
        ),
        (
            '{"channel": "", "prompt": "", "slack_message": "", "thread_ts": ""}',
            QueuedRequest("", "", "", ""),
        ),
        # A user included: a request is nobody's, whoever it names.
        (
            '{"channel": "C1", "prompt": "hi", "user": "U1", "priority": 3}',
            QueuedRequest("C1", "hi", None, None),
        ),
    ],
)
def test_parse_queued_request(body: str, expected: QueuedRequest):
    assert parse_queued_request(body) == expected


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ("", "A queued request is JSON."),
        ("not json", "A queued request is JSON."),
        ("{", "A queued request is JSON."),
        pytest.param(
            "9" * 5000, "A queued request is JSON.", id="more digits than Python reads"
        ),
        pytest.param(
            "[" * 100_000, "A queued request is JSON.", id="deeper than Python follows"
        ),
        ("null", "A queued request is a JSON object."),
        ("1", "A queued request is a JSON object."),
        ('"hi"', "A queued request is a JSON object."),
        ('["C1", "hi"]', "A queued request is a JSON object."),
        ("{}", "A queued request's `channel` is a string."),
        ('{"prompt": "hi"}', "A queued request's `channel` is a string."),
        (
            '{"channel": null, "prompt": "hi"}',
            "A queued request's `channel` is a string.",
        ),
        ('{"channel": "C1"}', "A queued request's `prompt` is a string."),
        (
            '{"channel": "C1", "prompt": ["hi"]}',
            "A queued request's `prompt` is a string.",
        ),
        (
            '{"channel": "C1", "prompt": "hi", "slack_message": true}',
            "A queued request's `slack_message` is a string.",
        ),
        (
            '{"channel": "C1", "prompt": "hi", "slack_message": {}}',
            "A queued request's `slack_message` is a string.",
        ),
        (
            '{"channel": "C1", "prompt": "hi", "thread_ts": 1796208575.627849}',
            "A queued request's `thread_ts` is a string.",
        ),
    ],
)
def test_parse_queued_request_of_anything_else(body: str, message: str):
    refused = parse_queued_request(body)

    assert isinstance(refused, NotARequestError)
    assert str(refused) == message


@pytest.mark.parametrize(
    ("request_", "expected"),
    [
        (
            QueuedRequest("C1", "Line one\n\nLine two", "**Issues**, as *asked*"),
            "**Issues**, as *asked*",
        ),
        (QueuedRequest("C1", "Line one\n\nLine two", None), "Line one\n\nLine two"),
        (QueuedRequest("C1", "Line one\n\nLine two", ""), "Line one\n\nLine two"),
    ],
)
def test_opening_text(request_: QueuedRequest, expected: str):
    assert opening_text(request_) == expected


NEW = QueuedRequest("C1", "hi")
IN_THREAD = QueuedRequest("C1", "hi", thread_ts="1.0")


@pytest.mark.parametrize(
    ("request_", "answer", "expected"),
    [
        (NEW, {"ts": "2.0"}, "2.0"),
        (IN_THREAD, {"ts": "2.0"}, "1.0"),
        # With a thread named, what Slack answered does not matter.
        (IN_THREAD, {}, "1.0"),
        (IN_THREAD, None, "1.0"),
    ],
)
def test_thread_of_answer(request_: QueuedRequest, answer: object, expected: str):
    assert thread_of_answer(request_, answer) == expected


@pytest.mark.parametrize("answer", [{}, {"ts": None}, {"ts": 2.0}, None, "2.0"])
def test_thread_of_answer_that_does_not_say_which(answer: object):
    refused = thread_of_answer(NEW, answer)

    assert isinstance(refused, NoTimestampError)
    assert str(refused) == "Slack's answer holds no `ts`."


PERSON = {"user": "U1", "text": "hello", "ts": "1.0"}
ANSWER = {"user": "U_BOT", "text": "answer", "ts": "2.0"}
OPENING = {
    "user": "U_BOT",
    "text": "posted",
    "ts": "3.0",
    "metadata": {"event_type": "cobito_opening", "event_payload": {}},
}
LATER_OPENING = {**OPENING, "ts": "4.0"}
DO_IT = QueuedRequest("C1", "Do it.")


@pytest.mark.parametrize(
    ("replies", "request_", "expected"),
    [
        # An opening that posted the prompt gives way to it.
        ([OPENING], DO_IT, [{"text": "Do it.", "ts": "3.0"}]),
        (
            [OPENING],
            QueuedRequest("C1", "Do it.", ""),
            [{"text": "Do it.", "ts": "3.0"}],
        ),
        # One that says something else stays.
        (
            [OPENING],
            QueuedRequest("C1", "Do it.", "posted"),
            [OPENING, {"text": "Do it.", "ts": "3.0"}],
        ),
        # And so does that of an earlier request.
        (
            [OPENING, ANSWER, LATER_OPENING],
            DO_IT,
            [OPENING, ANSWER, {"text": "Do it.", "ts": "4.0"}],
        ),
        # People may have written after it already.
        (
            [ANSWER, OPENING, PERSON],
            DO_IT,
            [ANSWER, PERSON, {"text": "Do it.", "ts": "1.0"}],
        ),
        ([PERSON, ANSWER], DO_IT, [PERSON, ANSWER, {"text": "Do it.", "ts": "2.0"}]),
        # The last reply does not say its time, or there is none.
        ([{"text": "x"}], DO_IT, [{"text": "x"}, {"text": "Do it.", "ts": None}]),
        (
            [{"text": "x", "ts": 1.0}],
            DO_IT,
            [{"text": "x", "ts": 1.0}, {"text": "Do it.", "ts": None}],
        ),
        ([], DO_IT, [{"text": "Do it.", "ts": None}]),
    ],
)
def test_add_request(
    replies: list[dict], request_: QueuedRequest, expected: list[dict]
):
    assert add_request(replies, request_, bot_user_id="U_BOT") == expected


@pytest.mark.parametrize(
    ("data", "expected"),
    [({"key": "hi", "other": 1}, "hi"), ({"key": ""}, "")],
)
def test_string(data: dict, expected: str):
    assert _string(data, "key") == expected


@pytest.mark.parametrize(
    "data",
    [
        {"other": "hi"},
        {"key": None},
        {"key": 1.5},
        {"key": True},
        {"key": ["hi"]},
        {"key": {}},
    ],
)
def test_string_that_is_none(data: dict):
    refused = _string(data, "key")

    assert isinstance(refused, NotARequestError)
    assert str(refused) == "A queued request's `key` is a string."


@pytest.mark.parametrize(
    ("data", "expected"),
    [
        ({"key": "hi", "other": 1}, "hi"),
        ({"key": ""}, ""),
        ({"key": None}, None),
        ({"other": "hi"}, None),
    ],
)
def test_optional_string(data: dict, expected: str | None):
    assert _optional_string(data, "key") == expected


@pytest.mark.parametrize(
    "data", [{"key": 1.5}, {"key": False}, {"key": ["hi"]}, {"key": {}}]
)
def test_optional_string_that_is_none(data: dict):
    refused = _optional_string(data, "key")

    assert isinstance(refused, NotARequestError)
    assert str(refused) == "A queued request's `key` is a string."


@pytest.mark.parametrize(
    ("outcome", "expected"),
    [
        ("1.0", True),
        ("", True),
        # No later delivery makes it a request.
        (NotARequestError("A queued request is JSON."), True),
        (RuntimeError("x"), False),
        (TimeoutError(), False),
        (ValueError("x"), False),
        (KeyError("ts"), False),
    ],
)
def test_is_done_with(outcome: str | Exception, expected: bool):
    assert is_done_with(outcome) is expected
