from __future__ import annotations

from itertools import product

from cobito import metadata_bytes

# What Slack counts each character as: "/" is escaped as "\/", and what is
# not ASCII as "\uXXXX", twice for a character outside the first plane.
COSTS = {"a": 1, " ": 1, "/": 2, '"': 2, "\\": 2, "\n": 2, "\x01": 6, "あ": 6, "😀": 12}


def test_metadata_is_counted_as_slack_escapes_it():
    assert metadata_bytes({}) == len("{}")
    for count in range(4):
        for characters in product(COSTS, repeat=count):
            text = "".join(characters)
            cost = sum(COSTS[character] for character in characters)

            assert metadata_bytes({"k": text}) == len('{"k":""}') + cost, text
            assert metadata_bytes({text: 1}) == len('{"":1}') + cost, text
            assert metadata_bytes({"k": [text, {"n": text}]}) == (
                len('{"k":["",{"n":""}]}') + 2 * cost
            ), text
