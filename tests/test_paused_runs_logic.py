from __future__ import annotations

import pytest

from cobito._paused_runs_logic import (
    NotAPausedRunError,
    paused_run_content,
    paused_run_key,
    read_paused_run,
)

ENDLESS: list = []
ENDLESS.append(ENDLESS)


@pytest.mark.parametrize(
    ("run_id", "expected"),
    [
        ("1", "paused-runs/1.json"),
        (
            "0c0fd6a4-6c4f-4c0b-9f6e-0a5d8a6f2b11",
            "paused-runs/0c0fd6a4-6c4f-4c0b-9f6e-0a5d8a6f2b11.json",
        ),
    ],
)
def test_paused_run_key(run_id: str, expected: str):
    assert paused_run_key(run_id) == expected


@pytest.mark.parametrize(
    ("run", "expected"),
    [
        ({"a": 1, "b": [True, None]}, b'{"a": 1, "b": [true, null]}'),
        ([], b"[]"),
        ({}, b"{}"),
        ("", b'""'),
        ("日本\n", rb'"\u65e5\u672c\n"'),
        # Half of a character, which UTF-8 has no bytes for.
        ("\ud800", rb'"\ud800"'),
        (1.5, b"1.5"),
        (0, b"0"),
        (True, b"true"),
        (None, b"null"),
    ],
)
def test_paused_run_content(run: object, expected: bytes):
    assert paused_run_content(run) == expected


@pytest.mark.parametrize(
    "run",
    [object(), {1, 2}, b"x", {"a": object()}, {("a",): 1}, ENDLESS],
)
def test_paused_run_content_of_no_json_value(run: object):
    refused = paused_run_content(run)

    assert isinstance(refused, NotAPausedRunError)
    assert str(refused) == "A paused run is a JSON value."


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        (b'{"a": 1, "b": [true, null]}', {"a": 1, "b": [True, None]}),
        (b"[]", []),
        (b"{}", {}),
        (b'""', ""),
        (rb'"\u65e5\u672c\n"', "日本\n"),
        (rb'"\ud800"', "\ud800"),
        (b"1.5", 1.5),
        (b"0", 0),
        (b"true", True),
        (b"null", None),
    ],
)
def test_read_paused_run(content: bytes, expected: object):
    assert read_paused_run(content) == expected


@pytest.mark.parametrize(
    "content",
    [
        b"",
        b"abc",
        b"{",
        b"\xff",
        pytest.param(b"[" * 100_000, id="deeper than Python follows"),
    ],
)
def test_read_paused_run_of_what_is_not_json(content: bytes):
    refused = read_paused_run(content)

    assert isinstance(refused, NotAPausedRunError)
    assert str(refused) == "What was kept as a paused run is not JSON."
