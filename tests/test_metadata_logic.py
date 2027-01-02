from __future__ import annotations

import pytest

from cobito import metadata_bytes


@pytest.mark.parametrize(
    ("metadata", "expected"),
    [
        ({}, len("{}")),
        ({"k": ""}, len('{"k":""}')),
        ({"k": "a b"}, len('{"k":"a b"}')),
        # Slashes are escaped as well as what JSON has escaped.
        ({"k": "/"}, len(r'{"k":"\/"}')),
        ({"k": '"\\\n'}, len(r'{"k":"\"\\\n"}')),
        ({"k": "\x01"}, len(r'{"k":"\u0001"}')),
        # What is not ASCII is too, twice for a character outside the first plane.
        ({"k": "あ"}, len(r'{"k":"\u3042"}')),
        ({"k": "😀"}, len(r'{"k":"\ud83d\ude00"}')),
        # Names count the same, and so does what is deeper.
        ({"/あ": 1}, len(r'{"\/\u3042":1}')),
        ({"k": ["/", {"n": "あ"}]}, len(r'{"k":["\/",{"n":"\u3042"}]}')),
        ({"a": 1, "b": None}, len('{"a":1,"b":null}')),
    ],
)
def test_metadata_bytes(metadata: dict, expected: int):
    assert metadata_bytes(metadata) == expected


CYCLE: dict = {}
CYCLE["k"] = CYCLE


@pytest.mark.parametrize(
    "metadata",
    [
        {"k": object()},
        {"k": {1}},
        {"k": b"a"},
        {("a", "b"): 1},
        {"k": 10**5000},
        CYCLE,
    ],
)
def test_metadata_bytes_of_no_json(metadata: dict):
    assert str(metadata_bytes(metadata)) == "Message metadata is JSON."
