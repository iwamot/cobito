from __future__ import annotations

from datetime import UTC, tzinfo
from typing import Never
from zoneinfo import ZoneInfo

import pytest
from form_samples import field_of, field_of_no_kind

from cobito._form_answer_logic import (
    FormValue,
    _all_chosen,
    _check_count,
    _check_length,
    _check_number,
    _chosen,
    _input_in,
    _is_within,
    _nothing_read,
    _Problem,
    _read_field,
    _shown_value,
    _typed_number,
    _written_moment,
    describe_answer,
    read_form,
)
from cobito._form_schema_logic import Form, FormChoice, FormField

TOKYO = ZoneInfo("Asia/Tokyo")
NEW_YORK = ZoneInfo("America/New_York")
CHOICES = (FormChoice("a", "Apple"), FormChoice("b", "Berry"), FormChoice("c", "Cocoa"))
NUMBERS = Form(
    (
        field_of("integer", name="a", title="A", required=True),
        field_of("integer", name="b", title="B"),
        field_of("integer", name="c", title="C", required=True),
    )
)
MOMENT = Form((field_of("date_time"),))
PICKED = {"values": {"q1.0": {"value": {"selected_date_time": 1_797_195_600}}}}


def _pressed(a: str, b: str, c: str) -> dict:
    """The state of a press, with what is typed for each of the numbers."""
    return {
        "values": {
            # Another form's field in the same message.
            "q2.0": {"value": {"value": "5"}},
            "q1.0": {"value": {"value": a}},
            "q1.1": {"value": {"value": b}},
            "q1.2": {"value": {"value": c}},
        }
    }


@pytest.mark.parametrize(
    ("form", "state", "expected"),
    [
        (NUMBERS, _pressed("7", "8", "9"), {"a": 7, "b": 8, "c": 9}),
        (NUMBERS, _pressed("7", "", "9"), {"a": 7, "c": 9}),
        # Every problem is told at once, and then no answer.
        (NUMBERS, _pressed("", "", ""), ["A: required.", "C: required."]),
        (NUMBERS, _pressed("x", "8", ""), ["A: A whole number.", "C: required."]),
        (NUMBERS, _pressed("7", "x", "9"), ["B: A whole number."]),
        # A press that says nothing of the form.
        (NUMBERS, {"values": {}}, ["A: required.", "C: required."]),
        (NUMBERS, None, ["A: required.", "C: required."]),
        # Nothing is required.
        (Form((field_of("text"),)), {"values": {}}, {}),
        # A form without fields asks for approval alone.
        (Form(()), {"values": {}}, {}),
        (Form(()), None, {}),
        # In UTC, with no time zone given.
        (MOMENT, PICKED, {"f": "2026-12-13T21:00:00Z"}),
    ],
)
def test_read_form(
    form: Form, state: object, expected: dict[str, FormValue] | list[str]
):
    assert read_form(form, form_id="q1", state=state) == expected


@pytest.mark.parametrize(
    ("time_zone", "expected"),
    [
        (UTC, {"f": "2026-12-13T21:00:00Z"}),
        (TOKYO, {"f": "2026-12-14T06:00:00+09:00"}),
    ],
)
def test_read_form_in_a_time_zone(time_zone: tzinfo, expected: dict[str, FormValue]):
    read = read_form(MOMENT, form_id="q1", state=PICKED, time_zone=time_zone)

    assert read == expected


@pytest.mark.parametrize(
    ("state", "expected"),
    [
        (
            {"values": {"q1.0": {"answer": {"type": "x", "value": "Hi"}}}},
            {"type": "x", "value": "Hi"},
        ),
        # Another block's.
        ({"values": {"q1.1": {"answer": {"type": "x", "value": "Hi"}}}}, {}),
        ({"values": {"q1.0": {"answer": None}}}, {}),
        ({"values": {"q1.0": {}}}, {}),
        ({"values": {"q1.0": None}}, {}),
        ({"values": {}}, {}),
        ({"values": None}, {}),
        ({}, {}),
        ("x", {}),
        (None, {}),
    ],
)
def test_input_in(state: object, expected: dict):
    assert _input_in(state, "q1.0") == expected


@pytest.mark.parametrize(
    ("form_field", "element", "expected"),
    [
        (field_of("boolean"), {"selected_option": {"value": "true"}}, True),
        (field_of("boolean"), {"selected_option": {"value": "false"}}, False),
        (
            field_of("choice", choices=CHOICES),
            {"selected_option": {"value": "1"}},
            "b",
        ),
        # In the order they were picked.
        (
            field_of("choices", choices=CHOICES),
            {"selected_options": [{"value": "2"}, {"value": "0"}]},
            ["c", "a"],
        ),
        (
            field_of("choices", choices=CHOICES, min_items=2),
            {"selected_options": [{"value": "0"}]},
            _Problem("Choose at least 2 options."),
        ),
        (field_of("date"), {"selected_date": "2026-12-23"}, "2026-12-23"),
        (
            field_of("date_time"),
            {"selected_date_time": 1_797_195_600},
            "2026-12-14T06:00:00+09:00",
        ),
        (field_of("text"), {"value": "あ <b>"}, "あ <b>"),
        (
            field_of("text", max_length=3),
            {"value": "abcd"},
            _Problem("Use up to 3 characters."),
        ),
        (field_of("number"), {"value": "2.5"}, 2.5),
        (field_of("number"), {"value": "x"}, _Problem("A number.")),
        (field_of("integer"), {"value": "7"}, 7),
        (field_of("integer"), {"value": "2.5"}, _Problem("A whole number.")),
    ],
)
def test_read_field(
    form_field: FormField, element: dict, expected: FormValue | _Problem
):
    read = _read_field(form_field, element, zone=TOKYO)

    assert read == expected
    # As Python has it, True equals 1.
    assert type(read) is type(expected)


CHOICE = field_of("choice", choices=CHOICES)
SOME = field_of("choices", choices=CHOICES, min_items=1)
TEXT = field_of("text", min_length=1)
NUMBER = field_of("number", minimum=1)


@pytest.mark.parametrize(
    ("form_field", "element"),
    [
        # Nobody filled it, and no limit is told of a field that is empty.
        (field_of("boolean"), {"selected_option": None}),
        (field_of("boolean"), {}),
        (CHOICE, {"selected_option": None}),
        (CHOICE, {}),
        (SOME, {"selected_options": []}),
        (SOME, {}),
        (field_of("date"), {"selected_date": None}),
        (field_of("date"), {}),
        (field_of("date_time"), {"selected_date_time": None}),
        (field_of("date_time"), {}),
        (TEXT, {"value": None}),
        (TEXT, {"value": ""}),
        (TEXT, {}),
        (NUMBER, {"value": None}),
        (NUMBER, {"value": ""}),
        (NUMBER, {}),
        # What an input of Slack's does not hold.
        (field_of("boolean"), {"selected_option": {"value": "x"}}),
        (field_of("boolean"), {"selected_option": {"value": True}}),
        (field_of("boolean"), {"selected_option": "true"}),
        (CHOICE, {"selected_option": {"value": "3"}}),
        (CHOICE, {"selected_option": ["1"]}),
        (SOME, {"selected_options": [{"value": "3"}]}),
        (SOME, {"selected_options": {"value": "1"}}),
        (field_of("date"), {"selected_date": ""}),
        (field_of("date"), {"selected_date": 0.5}),
        (field_of("date_time"), {"selected_date_time": "2026-12-23"}),
        (field_of("date_time"), {"selected_date_time": True}),
        (TEXT, {"value": 0.5}),
        (TEXT, {"value": ["x"]}),
        (NUMBER, {"value": 3}),
        (NUMBER, {"value": {}}),
    ],
)
def test_read_field_left_empty(form_field: FormField, element: dict):
    assert _read_field(form_field, element, zone=UTC) is None


@pytest.mark.parametrize(
    ("form_field", "element"),
    [
        (field_of_no_kind("x"), {}),
        (field_of_no_kind("Number"), {"value": "1"}),
        (field_of_no_kind(""), {"value": "x"}),
        (field_of_no_kind(None), {"selected_date": "x"}),
        (field_of_no_kind(1), {"value": "1"}),
    ],
)
def test_read_field_of_no_kind_there_is(form_field: FormField, element: dict):
    assert _read_field(form_field, element, zone=UTC) is None


@pytest.mark.parametrize("kind", ["x", "Number", "", None, 1])
def test_nothing_read(kind: Never):
    assert _nothing_read(kind) is None


@pytest.mark.parametrize(
    ("option", "expected"),
    [
        ({"value": "0"}, "a"),
        ({"value": "2"}, "c"),
        # No place there is.
        ({"value": "3"}, None),
        ({"value": "-1"}, None),
        ({"value": "9" * 5000}, None),
        # The choice itself is not its place.
        ({"value": "a"}, None),
        ({"value": ""}, None),
        ({"value": 0}, None),
        ({"value": None}, None),
        ({}, None),
        (None, None),
        ("0", None),
        (True, None),
        (["0"], None),
    ],
)
def test_chosen(option: object, expected: str | None):
    assert _chosen(CHOICE, option) == expected


@pytest.mark.parametrize(
    ("options", "expected"),
    [
        ([{"value": "0"}], ["a"]),
        ([{"value": "2"}, {"value": "0"}, {"value": "1"}], ["c", "a", "b"]),
        # What stands for no choice is left out.
        ([{"value": "3"}, {"value": "1"}, None, "0", {}], ["b"]),
        ([{"value": "9" * 5000}], []),
        ([], []),
        (None, []),
        ("0", []),
        (0.5, []),
        ({"value": "0"}, []),
    ],
)
def test_all_chosen(options: object, expected: list[str]):
    assert _all_chosen(SOME, options) == expected


@pytest.mark.parametrize(
    ("moment", "zone", "expected"),
    [
        (0, UTC, "1970-01-01T00:00:00Z"),
        (0, TOKYO, "1970-01-01T09:00:00+09:00"),
        (1_797_195_600, UTC, "2026-12-13T21:00:00Z"),
        (1_797_195_600, ZoneInfo("Asia/Kolkata"), "2026-12-14T02:30:00+05:30"),
        (1_782_907_200, NEW_YORK, "2026-07-01T08:00:00-04:00"),
        # Around both changes of the clocks.
        (1_772_949_600, NEW_YORK, "2026-03-08T01:00:00-05:00"),
        (1_772_953_200, NEW_YORK, "2026-03-08T03:00:00-04:00"),
        (1_793_509_200, NEW_YORK, "2026-11-01T01:00:00-04:00"),
        (1_793_512_800, NEW_YORK, "2026-11-01T01:00:00-05:00"),
        # Past the years a date can have.
        (10**12, UTC, None),
        (-(10**15), UTC, None),
        (10**400, UTC, None),
        (None, UTC, None),
        ("0", UTC, None),
        (0.5, UTC, None),
        (True, UTC, None),
        ([0], UTC, None),
        ({}, UTC, None),
    ],
)
def test_written_moment(moment: object, zone: tzinfo, expected: str | None):
    assert _written_moment(moment, zone) == expected


@pytest.mark.parametrize(
    ("form_field", "chosen", "expected"),
    [
        (field_of("choices"), ["a"], ["a"]),
        (
            field_of("choices", min_items=2, max_items=3),
            ["a"],
            _Problem("Choose 2 to 3 options."),
        ),
        (field_of("choices", min_items=2, max_items=3), ["b", "a"], ["b", "a"]),
        (
            field_of("choices", min_items=2, max_items=3),
            ["a", "b", "c"],
            ["a", "b", "c"],
        ),
        (
            field_of("choices", min_items=2, max_items=3),
            ["a", "b", "c", "d"],
            _Problem("Choose 2 to 3 options."),
        ),
        (
            field_of("choices", min_items=2),
            ["a"],
            _Problem("Choose at least 2 options."),
        ),
        (
            field_of("choices", max_items=1),
            ["a", "b"],
            _Problem("Choose up to 1 option."),
        ),
    ],
)
def test_check_count(
    form_field: FormField, chosen: list[str], expected: list[str] | _Problem
):
    assert _check_count(form_field, chosen) == expected


@pytest.mark.parametrize(
    ("form_field", "text", "expected"),
    [
        (field_of("text"), "あ", "あ"),
        # A character counts as one, however many bytes it is.
        (
            field_of("text", min_length=2, max_length=3),
            "あ",
            _Problem("Use 2 to 3 characters."),
        ),
        (field_of("text", min_length=2, max_length=3), "ああ", "ああ"),
        (field_of("text", min_length=2, max_length=3), "あああ", "あああ"),
        (
            field_of("text", min_length=2, max_length=3),
            "ああああ",
            _Problem("Use 2 to 3 characters."),
        ),
        (field_of("text", min_length=2), "a", _Problem("Use at least 2 characters.")),
        (field_of("text", max_length=1), "ab", _Problem("Use up to 1 character.")),
    ],
)
def test_check_length(form_field: FormField, text: str, expected: str | _Problem):
    assert _check_length(form_field, text) == expected


ONE_TO_THREE = field_of("number", minimum=1, maximum=3)
WHOLE_ONE_TO_THREE = field_of("integer", minimum=1, maximum=3)


@pytest.mark.parametrize(
    ("form_field", "text", "expected"),
    [
        (field_of("number"), "2.5", 2.5),
        (ONE_TO_THREE, "0.5", _Problem("A number from 1 to 3.")),
        (ONE_TO_THREE, "1", 1),
        (ONE_TO_THREE, "3", 3),
        (ONE_TO_THREE, "3.5", _Problem("A number from 1 to 3.")),
        (field_of("number", minimum=0), "0", 0),
        (field_of("number", minimum=0), "-1", _Problem("A number of at least 0.")),
        (WHOLE_ONE_TO_THREE, "0", _Problem("A whole number from 1 to 3.")),
        (WHOLE_ONE_TO_THREE, "1", 1),
        (WHOLE_ONE_TO_THREE, "3", 3),
        (WHOLE_ONE_TO_THREE, "4", _Problem("A whole number from 1 to 3.")),
        # No number of the kind.
        (NUMBER, "a", _Problem("A number of at least 1.")),
        (NUMBER, "inf", _Problem("A number of at least 1.")),
        (field_of("number"), "nan", _Problem("A number.")),
        (field_of("integer"), "1,000", _Problem("A whole number.")),
        (field_of("integer"), "2.5", _Problem("A whole number.")),
        (field_of("integer"), "1.0", _Problem("A whole number.")),
    ],
)
def test_check_number(form_field: FormField, text: str, expected: float | _Problem):
    assert _check_number(form_field, text) == expected


@pytest.mark.parametrize(
    ("amount", "low", "high", "expected"),
    [
        (3, None, None, True),
        (3, 3, 3, True),
        (3, 3, None, True),
        (3, None, 3, True),
        (3, 1, 9, True),
        (3, 4, None, False),
        (3, None, 2, False),
        (3.5, 3, 4, True),
        (3.5, 4, 9, False),
        (3.5, 1, 3, False),
        # Zero is a limit too.
        (0, 0, 0, True),
        (-1, 0, None, False),
        (1, None, 0, False),
    ],
)
def test_is_within(
    amount: float, low: float | None, high: float | None, expected: bool
):
    assert _is_within(amount, low, high) is expected


@pytest.mark.parametrize(
    ("text", "whole", "expected"),
    [
        ("0", True, 0),
        ("-1", True, -1),
        (" 10 ", True, 10),
        # Digits as a Japanese keyboard types them.
        ("１２", True, 12),
        # Past what a float holds.
        ("9" * 400, True, 10**400 - 1),
        ("1.0", True, None),
        ("10.5", True, None),
        ("1e2", True, None),
        ("7", False, 7),
        ("１２", False, 12),
        ("9" * 400, False, 10**400 - 1),
        ("10.5", False, 10.5),
        ("1e2", False, 100.0),
        ("aa", True, None),
        ("aa", False, None),
        ("", False, None),
        ("1 2", False, None),
        ("1,000", False, None),
        # Grouped as Python's source does.
        ("1_000", True, None),
        ("1_000", False, None),
        ("1_0.5", False, None),
        ("nan", False, None),
        ("inf", False, None),
        ("-inf", False, None),
        ("1e999", False, None),
        # More digits than Python reads as a number.
        ("9" * 5000, True, None),
        ("9" * 5000, False, None),
    ],
)
def test_typed_number(text: str, whole: bool, expected: float | None):
    assert _typed_number(text, whole=whole) == expected


FRUIT = (*CHOICES, FormChoice("<@U1>", "A & <B>"))
EVERY_KIND = Form(
    (
        field_of("boolean", name="ok", title="The ok"),
        field_of("choice", name="one", title="The one", choices=FRUIT),
        field_of("choices", name="many", title="The many", choices=FRUIT),
        field_of("text", name="text", title="R&D <b>"),
        field_of("number", name="count", title="The count"),
    )
)


@pytest.mark.parametrize(
    ("answer", "expected"),
    [
        ({}, ""),
        ({"one": "a"}, "*The one*: Apple"),
        # A line a field, in the form's order.
        (
            {"count": 3.0, "text": "hi", "many": ["b", "a"], "one": "a", "ok": True},
            (
                "*The ok*: Yes\n"
                "*The one*: Apple\n"
                "*The many*: Berry, Apple\n"
                "*R&amp;D &lt;b&gt;*: hi\n"
                "*The count*: 3"
            ),
        ),
        # Whatever markup it holds shows as typed, a label's too.
        ({"text": "<!channel>"}, "*R&amp;D &lt;b&gt;*: &lt;!channel&gt;"),
        ({"text": "&lt;"}, "*R&amp;D &lt;b&gt;*: &amp;lt;"),
        ({"many": ["b", "<@U1>"]}, "*The many*: Berry, A &amp; &lt;B&gt;"),
        # What is no field of the form is not shown.
        ({"other": "x", "ok": False}, "*The ok*: No"),
    ],
)
def test_describe_answer(answer: dict[str, FormValue], expected: str):
    assert describe_answer(EVERY_KIND, answer) == expected


@pytest.mark.parametrize(
    ("form_field", "value", "expected"),
    [
        (CHOICE, "a", "Apple"),
        (SOME, ["b", "a"], "Berry, Apple"),
        (SOME, [], ""),
        # No option of the field.
        (CHOICE, "x", "x"),
        (SOME, ["x", "a"], "x, Apple"),
        (TEXT, "a", "a"),
        (field_of("boolean"), True, "Yes"),
        (field_of("boolean"), False, "No"),
        (NUMBER, 3, "3"),
        (NUMBER, 3.0, "3"),
        (NUMBER, 2.5, "2.5"),
        (NUMBER, 10**400, "1" + "0" * 400),
        pytest.param(
            NUMBER, 10**5000, "(a number too long to write)", id="5001 digits"
        ),
    ],
)
def test_shown_value(form_field: FormField, value: FormValue, expected: str):
    assert _shown_value(form_field, value) == expected
