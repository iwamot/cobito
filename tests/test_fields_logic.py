from __future__ import annotations

from itertools import product

from cobito._fields_logic import (
    NoTimestampError,
    entries_in,
    fields_in,
    files_of,
    text_in,
    ts_of_message,
)

# What a field can hold, JSON's every kind of value among them.
VALUES: list[object] = [
    "",
    "x",
    "二行\n目",
    None,
    True,
    0,
    1.5,
    [],
    ["x"],
    {},
    {"a": 1},
]
# What is no set of fields at all.
NOT_FIELDS: list[object] = [None, "key", 1, True, ["key"], []]


def test_a_field_is_read_as_text_or_as_fields_only_where_it_holds_them():
    for value in VALUES:
        data = {"key": value, "other": "elsewhere"}
        assert text_in(data, "key") == (value if isinstance(value, str) else None)
        assert fields_in(data, "key") == (value if isinstance(value, dict) else {})
    for data in ({}, {"other": "x"}, *NOT_FIELDS):
        assert text_in(data, "key") is None
        assert fields_in(data, "key") == {}


def test_the_files_are_the_entries_that_have_fields_in_order():
    for count in range(4):
        for files in product(({"id": "F1"}, {}, "x", None, ["x"]), repeat=count):
            listed = [file for file in files if isinstance(file, dict)]
            assert files_of({"files": list(files)}) == listed
            sent = {"messages": list(files), "files": [{"id": "elsewhere"}]}
            assert entries_in(sent, "messages") == listed
    for reply in ({}, *({"files": odd} for odd in (None, "x", 1, {"id": "F1"}))):
        assert files_of(reply) == []
        assert entries_in(reply, "files") == []
    for data in NOT_FIELDS:
        assert entries_in(data, "files") == []


def test_a_message_is_known_by_the_timestamp_slack_answers_with():
    for ts in VALUES:
        read = ts_of_message({"ok": True, "ts": ts})
        if isinstance(ts, str):
            assert read == ts
        else:
            assert isinstance(read, NoTimestampError)
    for answer in ({}, {"ok": True}, *NOT_FIELDS):
        assert isinstance(ts_of_message(answer), NoTimestampError)
