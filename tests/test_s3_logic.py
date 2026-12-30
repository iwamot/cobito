from __future__ import annotations

from io import BytesIO

import pytest

from cobito._s3_logic import NoContentError, ObjectBody, body_in

BODY = BytesIO(b"abc")
EMPTY = BytesIO(b"")


@pytest.mark.parametrize(
    ("answer", "expected"),
    [
        ({"Body": BODY, "ContentLength": 3}, BODY),
        ({"Body": EMPTY, "ContentLength": 0}, EMPTY),
    ],
)
def test_body_in(answer: object, expected: ObjectBody):
    assert body_in(answer) is expected


@pytest.mark.parametrize(
    "answer",
    [
        {},
        {"Body": None},
        {"Body": "x"},
        {"Body": b"x"},
        {"Body": 1},
        {"Body": []},
        {"Body": {}},
        None,
        "x",
        b"x",
        1,
        [],
        # The body is in an answer, not one itself.
        BODY,
    ],
)
def test_body_in_an_answer_without_one(answer: object):
    refused = body_in(answer)

    assert isinstance(refused, NoContentError)
    assert str(refused) == "S3's answer holds no `Body` to read."
