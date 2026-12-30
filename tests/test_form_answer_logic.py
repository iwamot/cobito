from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from itertools import permutations, product
from typing import Never, cast
from zoneinfo import ZoneInfo

from form_samples import LIMITS, MARKUP, as_slack_shows, field_of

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
from cobito._form_blocks_logic import rule
from cobito._form_schema_logic import FieldKind, Form, FormChoice, FormField

# What can be typed for a number, and the number it is.
TYPED: dict[str, float | None] = {
    "0": 0,
    "-1": -1,
    "7": 7,
    " 10 ": 10,
    "10.5": 10.5,
    "2.5": 2.5,
    "1e2": 100.0,
    # Past what a float holds.
    "9" * 400: 10**400 - 1,
    "aa": None,
    "1,000": None,
    # Grouped as Python's source does.
    "1_000": None,
    "1_0.5": None,
    # Digits as a Japanese keyboard types them.
    "１２": 12,
    "nan": None,
    "inf": None,
    "-inf": None,
}


CHOICES = tuple(FormChoice(value, value.upper()) for value in "abc")

# What an input of each kind holds when filled, and what that answers; and the
# ways it is sent when nobody filled it.
READ: list[tuple[FieldKind, dict, FormValue, list[dict]]] = [
    (
        "boolean",
        {"selected_option": {"value": "true"}},
        True,
        [{"selected_option": None}],
    ),
    (
        "boolean",
        {"selected_option": {"value": "false"}},
        False,
        [{"selected_option": None}],
    ),
    ("choice", {"selected_option": {"value": "1"}}, "b", [{"selected_option": None}]),
    (
        "choices",
        {"selected_options": [{"value": "0"}]},
        ["a"],
        [{"selected_options": []}],
    ),
    ("date", {"selected_date": "2026-12-23"}, "2026-12-23", [{"selected_date": None}]),
    (
        "date_time",
        {"selected_date_time": 1_797_195_600},
        "2026-12-13T21:00:00Z",
        [{"selected_date_time": None}],
    ),
    ("text", {"value": "あ <b>"}, "あ <b>", [{"value": None}, {"value": ""}]),
    ("number", {"value": "2.5"}, 2.5, [{"value": None}, {"value": ""}]),
    ("integer", {"value": "7"}, 7, [{"value": None}, {"value": ""}]),
]


def test_an_input_is_read_as_its_kind_or_as_nothing_when_nobody_filled_it():
    for kind, filled, answer, unfilled in READ:
        asked = field_of(kind, choices=CHOICES)
        read = _read_field(asked, filled, zone=UTC)
        assert (type(read), read) == (type(answer), answer)
        # No limit is told of a field that is empty.
        limited = field_of(kind, choices=CHOICES, min_items=1, min_length=1, minimum=1)
        for empty in ({}, *unfilled):
            assert _read_field(limited, empty, zone=UTC) is None


# What no input of Slack's holds.
ODD: list[object] = [
    None,
    "x",
    "",
    0.5,
    True,
    [],
    ["x"],
    {},
    {"value": None},
    {"value": 0},
    {"value": "x"},
    {"value": "-1"},
    {"value": "3"},
    {"value": "9" * 5000},
]


def test_what_an_input_cannot_hold_is_no_answer():
    for kind, filled, _, _ in READ:
        [key] = filled
        asked = field_of(kind, choices=CHOICES)
        for odd in ODD:
            # Text is one thing that text, a number and a date can be.
            if key != "selected_option" and odd == "x":
                continue
            for given in (odd, [odd]) if key == "selected_options" else (odd,):
                assert _read_field(asked, {key: given}, zone=UTC) is None, (kind, given)


def test_an_option_is_the_choice_at_its_place():
    asked = field_of("choices", choices=CHOICES)
    for place, choice in enumerate(CHOICES):
        assert _chosen(asked, {"value": str(place)}) == choice.value
    for odd in ODD:
        assert _chosen(asked, odd) is None
        assert _all_chosen(asked, odd) == []
        assert _all_chosen(asked, [odd, {"value": "1"}, odd]) == ["b"]


def test_a_moment_is_written_unless_it_is_none():
    assert _written_moment(0, UTC) == "1970-01-01T00:00:00Z"
    assert _written_moment(0, ZoneInfo("Asia/Tokyo")) == "1970-01-01T09:00:00+09:00"
    for odd in (*ODD, 10**12, 10**400, -(10**15)):
        assert _written_moment(odd, UTC) is None


def test_options_are_read_in_the_order_they_were_picked():
    asked = field_of("choices", choices=CHOICES)
    for size in range(1, 4):
        for picked in permutations(range(3), size):
            selected = {"selected_options": [{"value": str(n)} for n in picked]}
            assert _read_field(asked, selected, zone=UTC) == ["abc"[n] for n in picked]


def test_a_date_time_is_the_moment_picked_in_the_pressers_time_zone():
    # Around both changes of the clocks in New York in 2026, and the epoch.
    moments = [
        0,
        1782907200,
        1797195600,
        *(change + n for change in (1772953200, 1793512800) for n in (-3600, 0, 3600)),
    ]
    for moment, name in product(
        moments, ("UTC", "Asia/Tokyo", "America/New_York", "Asia/Kolkata")
    ):
        zone = ZoneInfo(name)
        picked = {"selected_date_time": moment}
        written = _read_field(field_of("date_time"), picked, zone=zone)

        assert isinstance(written, str)
        assert datetime.fromisoformat(written).timestamp() == moment
        # The wall clock the presser saw, as time.localtime would show it.
        local = datetime.fromtimestamp(moment, zone)
        assert written.startswith(local.strftime("%Y-%m-%dT%H:%M:%S"))
        assert written.endswith("Z") == (name == "UTC")


def _checked(found: object, given: object, fits: bool, rule: str) -> None:
    assert found == (given if fits else _Problem(rule))


def test_an_amount_is_within_limits_up_to_and_with_them():
    for amount, low, high, within in (
        (3, None, None, True),
        (3, 3, 3, True),
        (3, 3, None, True),
        (3, None, 3, True),
        (3, 1, 9, True),
        (3, 4, None, False),
        (3, None, 2, False),
        (3.5, 3, 4, True),
        (3.5, 4, 9, False),
        (0, 0, 0, True),
    ):
        assert _is_within(amount, low, high) == within, (amount, low, high)


def test_a_number_is_read_as_typed_and_whole_ones_have_no_fraction():
    for text, number in TYPED.items():
        assert _typed_number(text, whole=False) == number, text
        whole = number is not None and "." not in text and "e" not in text
        assert _typed_number(text, whole=True) == (number if whole else None), text


def test_what_is_picked_or_typed_is_kept_within_the_limits_or_told_them():
    for low, high in LIMITS:
        for size in range(11):
            fits = (low is None or size >= low) and (high is None or size <= high)
            picks = field_of("choices", min_items=low, max_items=high)
            _checked(_check_count(picks, ["a"] * size), ["a"] * size, fits, rule(picks))
            typed = field_of("text", min_length=low, max_length=high)
            _checked(_check_length(typed, "あ" * size), "あ" * size, fits, rule(typed))
            for kind in ("number", "integer"):
                number = field_of(kind, minimum=low, maximum=high)
                _checked(_check_number(number, str(size)), size, fits, rule(number))
            half = field_of("number", minimum=low, maximum=high)
            above = (low is None or size + 0.5 >= low) and (
                high is None or size + 0.5 <= high
            )
            _checked(_check_number(half, f"{size}.5"), size + 0.5, above, rule(half))


def test_what_is_no_number_of_the_kind_is_told_what_is():
    for text in ("", "a", "1,000", "nan", "inf", "-inf", "1e999", "1 2"):
        for kind in ("number", "integer"):
            asked = field_of(kind, minimum=1)
            assert _check_number(asked, text) == _Problem(rule(asked))
    for text in ("1.0", "2.5", "1e3"):
        asked = field_of("integer")
        assert _check_number(asked, text) == _Problem("A whole number.")


def test_a_press_says_something_of_a_block_only_where_slack_puts_it():
    said = {"type": "plain_text_input", "value": "Hi"}
    assert _input_in({"values": {"q1.0": {"answer": said}}}, "q1.0") == said
    states: tuple[object, ...] = (
        None,
        "x",
        {},
        {"values": None},
        {"values": {}},
        {"values": {"q1.1": {"answer": said}}},
        {"values": {"q1.0": None}},
        {"values": {"q1.0": {}}},
        {"values": {"q1.0": {"answer": None}}},
    )
    for state in states:
        assert _input_in(state, "q1.0") == {}


def test_a_value_is_shown_by_its_label_where_it_has_one():
    choices = (FormChoice("a", "Apple"), FormChoice("b", "Berry"))
    picked = field_of("choices", choices=choices)
    typed = field_of("text")
    for form_field, value, shown in (
        (picked, "a", "Apple"),
        (picked, ["b", "a"], "Berry, Apple"),
        (picked, [], ""),
        (typed, "a", "a"),
        (typed, True, "Yes"),
        (typed, False, "No"),
        (typed, 3, "3"),
        (typed, 3.0, "3"),
        (typed, 2.5, "2.5"),
        (typed, 10**400, f"1{'0' * 400}"),
    ):
        assert _shown_value(form_field, value) == shown


def test_every_problem_is_told_at_once_or_else_every_answer_read():
    typed = {"": None, "x": "A whole number.", "7": 7}
    for texts in product(typed, repeat=3):
        for required in product((False, True), repeat=3):
            names = ("a", "b", "c")
            form = Form(
                tuple(
                    field_of("integer", name=name, title=name.upper(), required=needed)
                    for name, needed in zip(names, required, strict=True)
                )
            )
            problems, answer = [], {}
            for name, text, needed in zip(names, texts, required, strict=True):
                read = typed[text]
                if isinstance(read, str):
                    problems.append(f"{name.upper()}: {read}")
                elif read is not None:
                    answer[name] = read
                elif needed:
                    problems.append(f"{name.upper()}: required.")

            state = {
                "values": {
                    # Another form's field in the same message.
                    "q2.0": {"value": {"value": "9"}},
                    **{f"q1.{n}": {"value": {"value": t}} for n, t in enumerate(texts)},
                }
            }
            assert read_form(form, form_id="q1", state=state) == (problems or answer)


def test_a_form_is_read_in_the_time_zone_given_or_else_in_utc():
    state = {"values": {"q1.0": {"value": {"selected_date_time": 1_797_195_600}}}}
    form = Form((field_of("date_time"),))
    written = {"f": "2026-12-13T21:00:00Z"}
    assert read_form(form, form_id="q1", state=state) == written
    for zone, there in (
        (UTC, written),
        (ZoneInfo("Asia/Tokyo"), {"f": "2026-12-14T06:00:00+09:00"}),
    ):
        assert read_form(form, form_id="q1", state=state, time_zone=zone) == there


def test_an_answer_is_described_by_its_labels_a_line_a_field_in_form_order():
    fields: dict[str, tuple[FormField, FormValue, str]] = {
        "ok": (field_of("boolean"), True, "Yes"),
        "one": (field_of("choice", choices=CHOICES), "a", "A"),
        "text": (field_of("text"), "hi", "hi"),
        "count": (field_of("number"), 3.0, "3"),
    }
    form = Form(
        tuple(
            replace(asked, name=name, title=f"The {name}")
            for name, (asked, _, _) in fields.items()
        )
    )
    for size in range(len(fields) + 1):
        for filled in permutations(fields, size):
            answer = {name: fields[name][1] for name in filled}

            assert describe_answer(form, answer).splitlines() == [
                f"*The {name}*: {shown}"
                for name, (_, _, shown) in fields.items()
                if name in filled
            ]


def test_an_answer_shows_as_typed_whatever_markup_it_holds():
    for title, label, value in product(MARKUP, repeat=3):
        choices = (FormChoice("a", label), FormChoice(value, value))
        form = Form(
            (
                field_of("text", name="text", title=title),
                field_of("choices", name="many", title=title, choices=choices),
            )
        )
        answer: dict[str, FormValue] = {"text": value, "many": ["a", value]}

        assert as_slack_shows(describe_answer(form, answer)).splitlines() == [
            f"*{title}*: {value}",
            f"*{title}*: {label}, {value}",
        ]


def test_a_field_of_no_kind_there_is_reads_as_left_empty():
    for unknown in ("x", "Number", "", None, 1):
        kind = cast("Never", unknown)
        assert _nothing_read(kind) is None
        asked = field_of(kind)
        for element in ({}, {"value": "1"}, {"value": "x"}, {"selected_date": "x"}):
            assert _read_field(asked, element, zone=UTC) is None
