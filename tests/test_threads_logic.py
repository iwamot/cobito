from __future__ import annotations

import pytest

from cobito._threads_logic import (
    awaits_file_info,
    build_reply_from_post,
    file_as_told,
    parent_is_bots,
    with_files,
    with_newest,
)


@pytest.mark.parametrize(
    ("bot_user_id", "posts", "expected"),
    [
        ("U_BOT", [{"user": "U1", "text": "<@U_BOT> hi"}], True),
        ("U_BOT", [{"user": "U_BOT", "bot_id": "B1", "text": "hi"}], True),
        ("U_BOT", [{"user": "U1", "text": "hi"}], False),
        # Another app's, or one that mentions another.
        ("U_BOT", [{"user": "U2", "bot_id": "B2", "text": "hi"}], False),
        ("U_BOT", [{"user": "U1", "text": "<@U_BOT6> hi"}], False),
        # Only the parent counts, which comes first.
        (
            "U_BOT",
            [{"user": "U1", "text": "hi"}, {"user": "U_BOT", "text": "<@U_BOT>"}],
            False,
        ),
        (
            "U_BOT",
            [{"user": "U1", "text": "<@U_BOT> hi"}, {"user": "U1", "text": "hi"}],
            True,
        ),
        ("U_BOT", [], False),
        # A bot that does not know its own ID has no thread.
        (None, [{"user": "U_BOT", "text": "<@U_BOT> hi"}], False),
        (None, [], False),
    ],
)
def test_parent_is_bots(bot_user_id: str | None, posts: list[dict], expected: bool):
    assert parent_is_bots(bot_user_id, posts) is expected


@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        (
            {
                "type": "message",
                "ts": "1.1",
                "text": "hi",
                "blocks": [{"type": "rich_text", "elements": []}],
                "attachments": [{"text": "forwarded"}],
                "files": [{"id": "F1"}],
                "bot_id": "B1",
            },
            {
                "text": "hi",
                "blocks": [{"type": "rich_text", "elements": []}],
                "attachments": [{"text": "forwarded"}],
                "files": [{"id": "F1"}],
                "bot_id": "B1",
                "user": "U1",
            },
        ),
        # What the post leaves out reads as none.
        (
            {"type": "message", "ts": "1.1", "text": "hi"},
            {
                "text": "hi",
                "blocks": None,
                "attachments": None,
                "files": None,
                "bot_id": None,
                "user": "U1",
            },
        ),
        (
            {},
            {
                "text": None,
                "blocks": None,
                "attachments": None,
                "files": None,
                "bot_id": None,
                "user": "U1",
            },
        ),
    ],
)
def test_build_reply_from_post(payload: dict, expected: dict):
    assert build_reply_from_post(payload, "U1") == expected


@pytest.mark.parametrize(
    ("reply", "files", "expected"),
    [
        (
            {"text": "a", "files": [{"id": "F1"}]},
            [{"id": "F1", "name": "a.png"}],
            {"text": "a", "files": [{"id": "F1", "name": "a.png"}]},
        ),
        ({"text": "a", "files": [{"id": "F1"}]}, [], {"text": "a", "files": []}),
        ({"text": "a"}, [{"id": "F1"}], {"text": "a", "files": [{"id": "F1"}]}),
    ],
)
def test_with_files(reply: dict, files: list[dict], expected: dict):
    assert with_files(reply, files) == expected


CAME = {"id": "F1", "name": "a.png"}


@pytest.mark.parametrize(
    ("told", "expected"),
    [
        ({"id": "F1", "name": "b.png"}, {"id": "F1", "name": "b.png"}),
        ({}, {}),
        # Nothing was told.
        (None, CAME),
        ("x", CAME),
        (1, CAME),
        (True, CAME),
        (["name"], CAME),
        ([], CAME),
    ],
)
def test_file_as_told(told: object, expected: dict):
    assert file_as_told(CAME, told) == expected


@pytest.mark.parametrize(
    ("kept", "key", "size", "expected"),
    [
        ({}, "a", 1, [("a", "new")]),
        ({"a": "1"}, "b", 2, [("a", "1"), ("b", "new")]),
        # The oldest goes when there is no room.
        ({"a": "1", "b": "2"}, "c", 2, [("b", "2"), ("c", "new")]),
        ({"a": "1"}, "b", 1, [("b", "new")]),
        ({"a": "1", "b": "2", "c": "3"}, "d", 2, [("c", "3"), ("d", "new")]),
        # One that is there already stays where it is, and takes no more room.
        ({"a": "1", "b": "2"}, "a", 2, [("a", "new"), ("b", "2")]),
        ({"a": "1", "b": "2"}, "b", 2, [("a", "1"), ("b", "new")]),
    ],
)
def test_with_newest(
    kept: dict[str, str], key: str, size: int, expected: list[tuple[str, str]]
):
    # As a list, for the order to count.
    assert list(with_newest(kept, key, "new", size=size).items()) == expected


@pytest.mark.parametrize(
    ("file", "expected"),
    [
        # As Slack's event tells one first shared in a Slack Connect channel.
        ({"id": "F1", "file_access": "check_file_info"}, True),
        ({"id": "F1", "mode": "hosted", "file_access": "visible"}, False),
        ({"id": "F1", "mode": "tombstone"}, False),
        ({"id": "F1", "name": "a.png"}, False),
        # One without an ID cannot be asked about.
        ({"file_access": "check_file_info"}, False),
        ({"id": None, "file_access": "check_file_info"}, False),
        ({"id": 1, "file_access": "check_file_info"}, False),
        ({"id": ["F1"], "file_access": "check_file_info"}, False),
        ({}, False),
        ("check_file_info", False),
        (["file_access"], False),
        (None, False),
    ],
)
def test_awaits_file_info(file: object, expected: bool):
    assert awaits_file_info(file) is expected
