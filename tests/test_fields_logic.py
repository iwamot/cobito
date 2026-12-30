from __future__ import annotations

import pytest

from cobito._fields_logic import (
    NoTimestampError,
    entries_in,
    fields_in,
    files_of,
    text_in,
    ts_of_message,
)


@pytest.mark.parametrize(
    ("data", "expected"),
    [
        ({"key": "x", "other": "y"}, "x"),
        ({"key": "二行\n目"}, "二行\n目"),
        ({"key": ""}, ""),
        ({"key": None}, None),
        ({"key": True}, None),
        ({"key": 0}, None),
        ({"key": 1.5}, None),
        ({"key": ["x"]}, None),
        ({"key": {"a": 1}}, None),
        ({"other": "y"}, None),
        ({}, None),
        # What has no fields at all.
        (None, None),
        ("key", None),
        (1, None),
        (True, None),
        (["key"], None),
    ],
)
def test_text_in(data: object, expected: str | None):
    assert text_in(data, "key") == expected


@pytest.mark.parametrize(
    ("answer", "expected"),
    [
        ({"ok": True, "ts": "1.2"}, "1.2"),
        ({"ok": True, "ts": ""}, ""),
    ],
)
def test_ts_of_message(answer: object, expected: str):
    assert ts_of_message(answer) == expected


@pytest.mark.parametrize(
    "answer",
    [
        {"ok": True},
        {"ok": True, "ts": None},
        {"ok": True, "ts": 1.2},
        {"ok": True, "ts": ["1.2"]},
        {"ok": True, "message": {"ts": "1.2"}},
        {},
        None,
        "ts",
        ["ts"],
    ],
)
def test_ts_of_message_without_one(answer: object):
    refused = ts_of_message(answer)

    assert isinstance(refused, NoTimestampError)
    assert str(refused) == "Slack's answer holds no `ts`."


@pytest.mark.parametrize(
    ("data", "expected"),
    [
        ({"key": {"a": 1}, "other": {"b": 2}}, {"a": 1}),
        ({"key": {}}, {}),
        ({"key": None}, {}),
        ({"key": True}, {}),
        ({"key": 0}, {}),
        ({"key": "x"}, {}),
        ({"key": ["x"]}, {}),
        ({"other": {"b": 2}}, {}),
        ({}, {}),
        # What has no fields at all.
        (None, {}),
        ("key", {}),
        (1, {}),
        (True, {}),
        (["key"], {}),
    ],
)
def test_fields_in(data: object, expected: dict):
    assert fields_in(data, "key") == expected


@pytest.mark.parametrize(
    ("data", "expected"),
    [
        (
            {"key": [{"a": 1}, {}, {"a": 2}], "other": [{"b": 1}]},
            [{"a": 1}, {}, {"a": 2}],
        ),
        # An entry without fields is left out.
        ({"key": ["x", {"a": 1}, None, ["x"], {"a": 2}]}, [{"a": 1}, {"a": 2}]),
        ({"key": []}, []),
        ({"key": None}, []),
        ({"key": "x"}, []),
        ({"key": 1}, []),
        ({"key": {"a": 1}}, []),
        ({"other": [{"b": 1}]}, []),
        ({}, []),
        # What has no fields at all.
        (None, []),
        ("key", []),
        (1, []),
        (True, []),
        (["key"], []),
    ],
)
def test_entries_in(data: object, expected: list[dict]):
    assert entries_in(data, "key") == expected


@pytest.mark.parametrize(
    ("reply", "expected"),
    [
        ({"files": [{"id": "F1"}, {"id": "F2"}]}, [{"id": "F1"}, {"id": "F2"}]),
        ({"files": ["x", {"id": "F1"}, None]}, [{"id": "F1"}]),
        ({"files": None}, []),
        ({"files": {"id": "F1"}}, []),
        ({"text": "hi"}, []),
        ({}, []),
    ],
)
def test_files_of(reply: dict, expected: list[dict]):
    assert files_of(reply) == expected
