from __future__ import annotations

import html
import re
from copy import deepcopy
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta, timezone
from itertools import permutations, product
from zoneinfo import ZoneInfo

from slack_sdk.models.blocks import (
    ButtonElement,
    ContextBlock,
    MarkdownTextObject,
    Option,
    PlainTextObject,
)

from cobito import (
    MAX_FORM_CHOICES,
    Form,
    FormButton,
    FormValue,
    build_form_blocks,
    describe_answer,
    parse_form,
    read_form,
    replace_form_blocks,
    show_form_problems,
)
from cobito._form_logic import (
    FieldKind,
    FormChoice,
    FormField,
    _array_choices,
    _button,
    _check_count,
    _check_length,
    _check_number,
    _checked_choices,
    _choice_options,
    _clip,
    _clip_mrkdwn,
    _context,
    _count,
    _element,
    _escape,
    _field_block,
    _is_date,
    _is_legible,
    _legible,
    _number,
    _number_text,
    _option,
    _parse_field,
    _parse_string_field,
    _plain_text,
    _plural,
    _Problem,
    _range_text,
    _read_field,
    _rule,
    _string_choices,
    _timestamp,
    _titled_choices,
    _untitled_choices,
)

ABSENT = object()
FORM_ID = "q1"
BUTTONS = (
    FormButton(action_id="send", label="Send", value="accept", style="primary"),
    FormButton(action_id="decline", label="Decline", value="decline"),
)


def _schema(field: object, *, required: bool = False) -> dict:
    schema: dict = {"type": "object", "properties": {"f": field}}
    if required:
        schema["required"] = ["f"]
    return schema


def _form(schema: dict) -> Form:
    form = parse_form(schema)
    assert isinstance(form, Form), form
    return form


def _blocks(form: Form) -> list[dict]:
    return build_form_blocks(
        form, form_id=FORM_ID, field_action_id="value", buttons=BUTTONS
    )


def _input(form: Form, index: int = 0) -> dict:
    return _blocks(form)[index]["element"]


def _state(*elements: dict) -> dict:
    """A press's state, one element per field, shaped as Slack sends it."""
    return {
        "values": {
            f"{FORM_ID}.{index}": {"value": element}
            for index, element in enumerate(elements)
        }
    }


def _typed(text: str | None) -> dict:
    return {"type": "plain_text_input", "value": text}


# --- schemas that cannot be asked ------------------------------------------------

UNASKABLE: list[tuple[object, str]] = [
    ("string", "it is not a schema"),
    (None, "it is not a schema"),
    ({"type": "object"}, "its type 'object' cannot be asked"),
    ({}, "its type None cannot be asked"),
    ({"type": "string", "enum": []}, "it has no options"),
    ({"type": "string", "oneOf": []}, "it has no options"),
    ({"type": "string", "enum": "ab"}, "its options are not a list of strings"),
    ({"type": "string", "enum": ["a", 2]}, "its options are not a list of strings"),
    ({"type": "string", "oneOf": "a"}, "its options are not a list"),
    ({"type": "string", "oneOf": ["a"]}, "an option has no string value"),
    (
        {"type": "string", "oneOf": [{"const": "a"}, {"const": 1, "title": "One"}]},
        "an option has no string value",
    ),
    ({"type": "array"}, "its items are not a schema"),
    (
        {"type": "array", "items": {"type": "string"}},
        "its items are not a list of options",
    ),
    ({"type": "array", "items": {"enum": []}}, "it has no options"),
]


def test_one_field_that_cannot_be_asked_refuses_the_whole_form_saying_why():
    good = {"type": "string"}
    for (bad, reason), before, after in product(UNASKABLE, range(3), range(3)):
        properties = {
            **{f"before{n}": good for n in range(before)},
            "bad": bad,
            **{f"after{n}": good for n in range(after)},
        }

        assert parse_form({"type": "object", "properties": properties}) == (
            f"field 'bad': {reason}"
        )


def test_a_schema_that_is_no_object_of_fields_is_refused():
    not_an_object = "the answer it asks for is not an object of fields"
    for schema in (
        None,
        "object",
        [],
        {},
        {"type": "array"},
        {"properties": {"f": {}}},
    ):
        assert parse_form(schema) == not_an_object
    for properties in ({}, {"properties": {}}, {"properties": None}):
        assert parse_form({"type": "object", **properties}) == "it asks for no fields"
    for required in ("f", {"f": True}, 1):
        schema = {**_schema({"type": "string"}), "required": required}
        assert parse_form(schema) == "its required fields are not a list"


def test_options_are_shown_all_or_refused_past_what_slack_holds():
    assert MAX_FORM_CHOICES == 100
    for count in (1, 2, 99, 100, 101, 250):
        values = [f"v{n}" for n in range(count)]
        constants = [{"const": value} for value in values]
        for field in (
            {"type": "string", "enum": values},
            {"type": "string", "oneOf": constants},
            {"type": "array", "items": {"enum": values}},
            {"type": "array", "items": {"anyOf": constants}},
        ):
            if count <= 100:
                options = _input(_form(_schema(field)))["options"]
                assert [o["text"]["text"] for o in options] == values
            else:
                assert parse_form(_schema(field)) == (
                    f"field 'f': it has {count} options, over the 100 Slack can show"
                )


# --- how a form is shown -----------------------------------------------------------

WIDGETS: list[tuple[dict, str]] = [
    ({"type": "boolean"}, "radio_buttons"),
    ({"type": "string", "enum": ["a", "b"]}, "static_select"),
    ({"type": "array", "items": {"enum": ["a", "b"]}}, "multi_static_select"),
    ({"type": "string", "format": "date"}, "datepicker"),
    ({"type": "string", "format": "date-time"}, "datetimepicker"),
    ({"type": "string"}, "plain_text_input"),
    ({"type": "string", "format": "email"}, "plain_text_input"),
    ({"type": "integer"}, "plain_text_input"),
    ({"type": "number"}, "plain_text_input"),
]


def test_a_form_is_an_input_per_field_in_order_with_its_buttons_under_them():
    for count in range(1, 4):
        for fields in product(WIDGETS, repeat=count):
            properties = {f"f{n}": spec for n, (spec, _) in enumerate(fields)}
            form = _form({"type": "object", "properties": properties})
            for buttons in ((), BUTTONS[:1], BUTTONS):
                blocks = build_form_blocks(
                    form, form_id=FORM_ID, field_action_id="value", buttons=buttons
                )

                inputs = blocks[:count]
                assert [b["type"] for b in inputs] == ["input"] * count
                assert [b["element"]["type"] for b in inputs] == [w for _, w in fields]
                assert [b["label"]["text"] for b in inputs] == list(properties)
                assert {b["element"]["action_id"] for b in inputs} == {"value"}
                assert [b["block_id"] for b in blocks] == [
                    *(f"{FORM_ID}.{n}" for n in range(count)),
                    *([f"{FORM_ID}.actions"] if buttons else []),
                ]
                shown = [
                    FormButton(
                        action_id=element["action_id"],
                        label=element["text"]["text"],
                        value=element["value"],
                        style=element.get("style"),
                    )
                    for block in blocks[count:]
                    for element in block["elements"]
                ]
                assert shown == list(buttons)


def _clipped(text: str, limit: int) -> bool:
    return len(text) == limit and text.endswith("…")


def test_the_label_is_the_title_or_name_marked_when_required():
    for title, required in product(
        (ABSENT, "", 3, "Name", "t" * 1989, "t" * 1990, "t" * 2000, "t" * 2001),
        (False, True),
    ):
        spec = {"type": "string"} | ({} if title is ABSENT else {"title": title})
        block = _blocks(_form(_schema(spec, required=required)))[0]

        named = title if isinstance(title, str) and title else "f"
        whole = f"{named} (required)" if required else named
        label = block["label"]["text"]
        if len(whole) <= 2000:
            assert label == whole
        else:
            assert _clipped(label, 2000)
            assert whole.startswith(label[:-1])


# What a range of counts is said as, for the ways it can be bounded.
RANGES: list[tuple[int | None, int | None, str | None]] = [
    (None, None, None),
    (0, None, "at least 0 {}s"),
    (1, None, "at least 1 {}"),
    (2, None, "at least 2 {}s"),
    (None, 0, "up to 0 {}s"),
    (None, 1, "up to 1 {}"),
    (None, 3, "up to 3 {}s"),
    (1, 1, "1 {}"),
    (2, 2, "2 {}s"),
    (0, 1, "0 to 1 {}"),
    (2, 3, "2 to 3 {}s"),
]
# And a range of numbers.
NUMBERS: list[tuple[object, object, str]] = [
    (ABSENT, ABSENT, ""),
    (True, "9", ""),
    (0.5, ABSENT, " of at least 0.5"),
    (0, ABSENT, " of at least 0"),
    (ABSENT, 2.0, " of at most 2"),
    (1, 10, " from 1 to 10"),
    (-1.5, 1, " from -1.5 to 1"),
]
OPTIONS = {"type": "array", "items": {"enum": ["a", "b", "c", "d"]}}


def _bounded(spec: dict, low_key: str, low: object, high_key: str, high: object):
    bounds = {low_key: low, high_key: high}
    return {**spec, **{k: v for k, v in bounds.items() if v not in (None, ABSENT)}}


def _ruled() -> list[tuple[dict, str | None]]:
    """Fields with each kind of limit, and what is said of the limit."""
    fields: list[tuple[dict, str | None]] = [
        (spec, None) for spec, widget in WIDGETS if widget != "plain_text_input"
    ]
    for low, high, words in RANGES:
        text = _bounded({"type": "string"}, "minLength", low, "maxLength", high)
        picks = _bounded(OPTIONS, "minItems", low, "maxItems", high)
        fields += [
            (text, words and f"Use {words.format('character')}."),
            (picks, words and f"Choose {words.format('option')}."),
        ]
    for low, high, words in NUMBERS:
        for kind, noun in (("integer", "A whole number"), ("number", "A number")):
            field = _bounded({"type": kind}, "minimum", low, "maximum", high)
            fields.append((field, f"{noun}{words}."))
    return fields


def test_the_hint_is_the_description_then_what_the_field_accepts():
    for (spec, rule), description in product(
        _ruled(), (ABSENT, "", 3, "Tell me.", "d" * 2100)
    ):
        field = spec | ({} if description is ABSENT else {"description": description})
        hint = _blocks(_form(_schema(field)))[0].get("hint")

        said = description if isinstance(description, str) else ""
        whole = " ".join(part for part in (said, rule) if part)
        if not whole:
            assert hint is None
        elif len(whole) <= 2000:
            assert hint == {"type": "plain_text", "text": whole}, field
        else:
            assert hint is not None
            assert _clipped(hint["text"], 2000)


def test_options_show_their_titles_or_else_their_values():
    titles = (ABSENT, "", 3, "A", "o" * 75, "o" * 76)
    for pair in product(titles, repeat=2):
        options = [
            {"const": value} | ({} if title is ABSENT else {"title": title})
            for value, title in zip("ab", pair, strict=True)
        ]
        usable = [isinstance(title, str) and title != "" for title in pair]
        each = [t if u else v for t, u, v in zip(pair, usable, "ab", strict=True)]
        # The older names beside `enum` are used only when all of them can be.
        together = list(pair) if all(usable) else ["a", "b"]
        for field, expected in (
            ({"type": "string", "oneOf": options}, each),
            ({"type": "array", "items": {"anyOf": options}}, each),
            (
                {
                    "type": "string",
                    "enum": ["a", "b"],
                    "enumNames": [None if t is ABSENT else t for t in pair],
                },
                together,
            ),
            ({"type": "string", "enum": ["a", "b"], "enumNames": ["A"]}, ["a", "b"]),
            ({"type": "string", "enum": ["a", "b"], "enumNames": "AB"}, ["a", "b"]),
        ):
            shown = _input(_form(_schema(field)))["options"]
            for option, label in zip(shown, expected, strict=True):
                text = option["text"]["text"]
                if len(str(label)) <= 75:
                    assert text == label
                else:
                    assert _clipped(text, 75)


def test_slack_is_given_the_limits_it_can_enforce():
    counts = (None, True, 2.5, 0, 1, 2, 3000, 3001)
    for low, high in product(counts, repeat=2):
        text = _input(
            _form(
                _schema(
                    _bounded({"type": "string"}, "minLength", low, "maxLength", high)
                )
            )
        )
        picks = _input(
            _form(_schema(_bounded(OPTIONS, "minItems", low, "maxItems", high)))
        )
        whole = [n if type(n) is int else None for n in (low, high)]
        # Slack takes lengths of 0 to 3000 at least and 1 to 3000 at most, and
        # one option at most or more; the rest is checked when it is sent.
        assert text.get("min_length") == (
            whole[0] if whole[0] in (0, 1, 2, 3000) else None
        )
        assert text.get("max_length") == (
            whole[1] if whole[1] in (1, 2, 3000) else None
        )
        assert picks.get("max_selected_items") == (whole[1] or None)


# --- a form sent as it was shown reads back its defaults -------------------------

# Fields of every kind, each with the values it offers (in its order) and
# the rule a value out of its limits is reported with.
FIELDS: list[tuple[dict, tuple[str, ...] | None, str | None]] = [
    ({"type": "boolean"}, None, None),
    ({"type": "string", "enum": ["a", "b", "c"]}, ("a", "b", "c"), None),
    ({"type": "string", "enum": ["a", "a", "b"]}, ("a", "a", "b"), None),
    ({"type": "string", "enum": ["", "<&>", "日本"]}, ("", "<&>", "日本"), None),
    (
        {"type": "string", "oneOf": [{"const": "a", "title": "A"}, {"const": "b"}]},
        ("a", "b"),
        None,
    ),
    ({"type": "array", "items": {"enum": ["a", "b", "c"]}}, ("a", "b", "c"), None),
    (
        {"type": "array", "items": {"enum": ["a", "b", "c"]}, "minItems": 2},
        ("a", "b", "c"),
        "Choose at least 2 options.",
    ),
    (
        {"type": "array", "items": {"enum": ["a", "b", "c"]}, "maxItems": 1},
        ("a", "b", "c"),
        "Choose up to 1 option.",
    ),
    ({"type": "array", "items": {"enum": ["a", "a", "b"]}}, ("a", "a", "b"), None),
    (
        {
            "type": "array",
            "items": {
                "anyOf": [{"const": "x" * 200, "title": "Long"}, {"const": "<&>"}]
            },
        },
        ("x" * 200, "<&>"),
        None,
    ),
    ({"type": "string", "format": "date"}, None, None),
    ({"type": "string", "format": "date-time"}, None, None),
    ({"type": "string"}, None, None),
    ({"type": "string", "minLength": 2}, None, "Use at least 2 characters."),
    ({"type": "string", "maxLength": 1}, None, "Use up to 1 character."),
    ({"type": "integer"}, None, "A whole number."),
    (
        {"type": "integer", "minimum": 1, "maximum": 10},
        None,
        "A whole number from 1 to 10.",
    ),
    ({"type": "number"}, None, "A number."),
    ({"type": "number", "minimum": 0}, None, "A number of at least 0."),
]

# A date-time default, as the presser in each zone reads it back.
DATE_TIMES = {
    "2026-12-13T21:00:00Z": {
        None: "2026-12-13T21:00:00Z",
        "Asia/Tokyo": "2026-12-14T06:00:00+09:00",
    },
    # Without an offset, it is read as UTC.
    "2026-12-13T21:00:00": {
        None: "2026-12-13T21:00:00Z",
        "Asia/Tokyo": "2026-12-14T06:00:00+09:00",
    },
    "2026-12-13T21:00:00-03:30": {
        None: "2026-12-14T00:30:00Z",
        "Asia/Tokyo": "2026-12-14T09:30:00+09:00",
    },
    # A date alone is midnight.
    "2026-12-23": {
        None: "2026-12-23T00:00:00Z",
        "Asia/Tokyo": "2026-12-23T09:00:00+09:00",
    },
    "2024-02-29": {
        None: "2024-02-29T00:00:00Z",
        "Asia/Tokyo": "2024-02-29T09:00:00+09:00",
    },
}
DATES = ("2026-12-23", "2024-02-29")

DEFAULTS: list[object] = [
    ABSENT,
    True,
    False,
    0,
    1,
    -1,
    -3,
    2,
    3,
    42,
    2.0,
    2.5,
    -0.0,
    10,
    11,
    1e20,
    "",
    " ",
    "a",
    "b",
    "c",
    "yes",
    "ab",
    "<&>",
    "日本",
    "x" * 200,
    "2026-02-29",
    "2026-13-01",
    "soon",
    *DATE_TIMES,
    [],
    ["a"],
    ["c", "a"],
    ["a", "a"],
    ["b", "a", "c"],
    ["<&>", "x" * 200],
    ["d"],
    [1],
    [["a"]],
    {"a": 1},
]


def _untouched(element: dict) -> dict:
    """What an input holds when nobody changed it: its initial value."""
    holds = {
        "radio_buttons": ("initial_option", "selected_option"),
        "static_select": ("initial_option", "selected_option"),
        "multi_static_select": ("initial_options", "selected_options"),
        "datepicker": ("initial_date", "selected_date"),
        "datetimepicker": ("initial_date_time", "selected_date_time"),
        "plain_text_input": ("initial_value", "value"),
    }
    initial, current = holds[element["type"]]
    return {"type": element["type"], current: element.get(initial)}


def _starts_with(spec: dict, values: tuple[str, ...] | None, default: object):
    """
    The value a field starts with, read from the schema: a default of the
    field's own type, and for a choice one of its values. ABSENT when the
    field starts empty.
    """
    kind = spec["type"]
    if kind == "boolean":
        return default if isinstance(default, bool) else ABSENT
    if values is not None and kind == "string":
        return default if isinstance(default, str) and default in values else ABSENT
    if values is not None:
        if not (
            isinstance(default, list)
            and default
            and all(isinstance(v, str) and v in values for v in default)
        ):
            return ABSENT
        # A select shows its options in its own order.
        return [v for v in values if v in default]
    if spec.get("format") == "date":
        return default if default in DATES else ABSENT
    if spec.get("format") == "date-time":
        return default if isinstance(default, str) and default in DATE_TIMES else ABSENT
    if kind == "string":
        return default if isinstance(default, str) and default else ABSENT
    is_number = isinstance(default, int | float) and not isinstance(default, bool)
    return default if is_number else ABSENT


def _fits(spec: dict, value: object) -> bool:
    if isinstance(value, list):
        return spec.get("minItems", 0) <= len(value) <= spec.get("maxItems", len(value))
    if isinstance(value, str):
        return (
            spec.get("minLength", 0) <= len(value) <= spec.get("maxLength", len(value))
        )
    assert isinstance(value, int | float)
    if spec["type"] == "integer" and value != int(value):
        return False
    return spec.get("minimum", value) <= value <= spec.get("maximum", value)


def test_a_form_sent_as_shown_reads_back_its_default():
    count = 0
    for (spec, values, rule), default, required, zone in product(
        FIELDS, DEFAULTS, [False, True], [None, "Asia/Tokyo"]
    ):
        field = spec if default is ABSENT else {**spec, "default": default}
        given = deepcopy(field)
        form = _form(_schema(field, required=required))
        assert field == given
        element = _input(form)
        # A started option is one of the select's own.
        for picked in [element.get("initial_option")] + element.get(
            "initial_options", []
        ):
            assert picked is None or picked in element["options"], field
        read = read_form(
            form, form_id=FORM_ID, state=_state(_untouched(element)), time_zone=zone
        )
        start = _starts_with(spec, values, default)
        if start is ABSENT:
            # Nothing is shown in it but, for a text input, empty text.
            shown = [k for k, v in element.items() if k.startswith("initial_")]
            assert shown in ([], ["initial_value"]), field
            assert element.get("initial_value", "") == "", field
            expected: object = ["f: required."] if required else {}
        elif spec.get("format") == "date-time":
            expected = {"f": DATE_TIMES[start][zone]}
        elif (
            spec["type"] == "boolean" or values is not None and spec["type"] == "string"
        ):
            expected = {"f": start}
        else:
            # Shown as given, even when it is out of the field's limits: that
            # is the schema's to get right, and the send says what is wrong.
            expected = {"f": start} if _fits(spec, start) else [f"f: {rule}"]
        assert read == expected, (field, required, zone)
        count += 1
    assert count > 1000


# --- a press reads what was picked or typed ----------------------------------------


def test_a_press_reads_the_picked_options_in_the_order_they_were_picked():
    for spec, values, rule in FIELDS:
        if values is None:
            continue
        form = _form(_schema(spec))
        options = _input(form)["options"]
        if spec["type"] == "string":
            for option, value in zip(options, values, strict=True):
                state = _state({"type": "static_select", "selected_option": option})
                assert read_form(form, form_id=FORM_ID, state=state) == {"f": value}
            continue
        for size in range(1, len(options) + 1):
            for picked in permutations(range(len(options)), size):
                state = _state(
                    {
                        "type": "multi_static_select",
                        "selected_options": [options[i] for i in picked],
                    }
                )
                chosen = [values[i] for i in picked]
                expected = {"f": chosen} if _fits(spec, chosen) else [f"f: {rule}"]
                assert read_form(form, form_id=FORM_ID, state=state) == expected


def test_a_press_reads_yes_and_no_as_booleans():
    form = _form(_schema({"type": "boolean"}))
    options = _input(form)["options"]
    assert [o["text"]["text"] for o in options] == ["Yes", "No"]
    for option, value in zip(options, (True, False), strict=True):
        state = _state({"type": "radio_buttons", "selected_option": option})
        assert read_form(form, form_id=FORM_ID, state=state) == {"f": value}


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
    "nan": None,
    "inf": None,
    "-inf": None,
}


def test_a_typed_value_is_read_or_told_what_the_field_accepts():
    for spec, rule in _ruled():
        form = _form(_schema({"title": "Count", **spec}))
        if _input(form)["type"] != "plain_text_input":
            continue
        if spec["type"] == "string":
            for length in (1, 2, 3, 4):
                text = "あ" * length
                read = read_form(form, form_id=FORM_ID, state=_state(_typed(text)))
                fits = _fits(spec, text)
                assert read == ({"f": text} if fits else [f"Count: {rule}"]), spec
            continue
        limits = {
            k: v for k, v in spec.items() if type(v) in (int, float) or k == "type"
        }
        for text, number in TYPED.items():
            read = read_form(form, form_id=FORM_ID, state=_state(_typed(text)))
            whole = "." not in text and "e" not in text
            fits = (
                number is not None
                and (spec["type"] == "number" or whole)
                and _fits(limits, number)
            )
            assert read == ({"f": number} if fits else [f"Count: {rule}"]), (spec, text)


def test_a_text_past_what_slack_can_limit_is_checked_when_sent():
    form = _form(_schema({"type": "string", "maxLength": 3001}))
    for length, fits in ((3001, True), (3002, False)):
        text = "a" * length
        assert read_form(form, form_id=FORM_ID, state=_state(_typed(text))) == (
            {"f": text} if fits else ["f: Use up to 3001 characters."]
        )


# The ways Slack, or a message changed since, sends a field nobody filled.
EMPTY: dict[str, list[dict]] = {
    "plain_text_input": [{"value": None}, {"value": ""}],
    "radio_buttons": [{"selected_option": None}],
    "static_select": [{"selected_option": None}],
    "multi_static_select": [{"selected_options": []}],
    "datepicker": [{"selected_date": None}],
    "datetimepicker": [{"selected_date_time": None}],
}


def test_a_field_nobody_filled_is_left_out_or_required():
    absent: list[object] = [
        None,
        {},
        {"values": None},
        {"values": {}},
        {"values": {"q1.0": {}}},
        {"values": {"q1.0": {"value": None}}},
        # Another form's field in the same message.
        {"values": {"q2.0": {"value": _typed("x")}}},
    ]
    for (spec, _), required in product(_ruled(), (False, True)):
        form = _form(_schema(spec, required=required))
        widget = _input(form)["type"]
        states = [_state({"type": widget, **empty}) for empty in EMPTY[widget]]
        for state in [*states, *absent]:
            assert read_form(form, form_id=FORM_ID, state=state) == (
                ["f: required."] if required else {}
            ), (spec, state)


def test_every_problem_is_told_at_once_or_else_every_answer_read():
    typed = {"": None, "x": "A whole number.", "7": 7}
    for texts in product(typed, repeat=3):
        for required in product((False, True), repeat=3):
            names = ("a", "b", "c")
            form = _form(
                {
                    "type": "object",
                    "properties": {
                        name: {"type": "integer", "title": name.upper()}
                        for name in names
                    },
                    "required": [n for n, r in zip(names, required, strict=True) if r],
                }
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

            state = _state(*(_typed(text) for text in texts))
            assert read_form(form, form_id=FORM_ID, state=state) == (problems or answer)


def test_a_date_time_is_the_moment_picked_in_the_pressers_time_zone():
    # Around both changes of the clocks in New York in 2026, and the epoch.
    moments = [
        0,
        1782907200,
        1797195600,
        *(change + n for change in (1772953200, 1793512800) for n in (-3600, 0, 3600)),
    ]
    form = _form(_schema({"type": "string", "format": "date-time"}))
    for moment, zone in product(
        moments, (None, "UTC", "Asia/Tokyo", "America/New_York", "Asia/Kolkata")
    ):
        state = _state({"type": "datetimepicker", "selected_date_time": moment})
        read = read_form(form, form_id=FORM_ID, state=state, time_zone=zone)

        assert isinstance(read, dict)
        written = str(read["f"])
        assert datetime.fromisoformat(written).timestamp() == moment
        # The wall clock the presser saw, as time.localtime would show it.
        local = datetime.fromtimestamp(moment, ZoneInfo(zone or "UTC"))
        assert written.startswith(local.strftime("%Y-%m-%dT%H:%M:%S"))
        assert written.endswith("Z") == (zone in (None, "UTC"))


# --- once a form is answered -------------------------------------------------------


def test_an_answer_is_described_by_its_labels_a_line_a_field_in_form_order():
    choices = [{"const": "a", "title": "A"}, {"const": "b"}]
    fields: dict[str, tuple[dict, FormValue, str]] = {
        "ok": ({"type": "boolean"}, True, "Yes"),
        "one": ({"type": "string", "oneOf": choices}, "a", "A"),
        "many": ({"type": "array", "items": {"anyOf": choices}}, ["b", "a"], "b, A"),
        "text": ({"type": "string"}, "hi", "hi"),
        "count": ({"type": "number"}, 3.0, "3"),
        "long": ({"type": "integer"}, 10**400, f"1{'0' * 400}"),
        "no": ({"type": "boolean"}, False, "No"),
    }
    form = _form(
        {
            "type": "object",
            "properties": {
                name: {**spec, "title": f"The {name}"}
                for name, (spec, _, _) in fields.items()
            },
        }
    )
    for size in range(len(fields) + 1):
        for filled in permutations(fields, size):
            answer = {name: fields[name][1] for name in filled}

            assert describe_answer(form, answer).splitlines() == [
                f"*The {name}*: {shown}"
                for name, (_, _, shown) in fields.items()
                if name in filled
            ]


# Text that mrkdwn would read as something else than what was typed, and text
# it would not.
MARKUP = [
    "R&D",
    "a < b > c",
    "<!channel>",
    "<@U123>",
    "<https://a.example|b>",
    "&amp;",
    "&lt;!here&gt;",
    'it\'s "10%"',
    "表",
]


def _shown(mrkdwn: str) -> str:
    """What Slack shows of mrkdwn that is to hold no markup of its own."""
    assert not re.search("[<>]", mrkdwn), mrkdwn
    assert not re.search("&(?!(amp|lt|gt);)", mrkdwn), mrkdwn
    return html.unescape(mrkdwn)


def test_an_answer_shows_as_typed_whatever_markup_it_holds():
    for title, label, value in product(MARKUP, repeat=3):
        choices = [{"const": "a", "title": label}, {"const": value}]
        fields: dict[str, dict] = {
            "text": {"type": "string"},
            "one": {"type": "string", "oneOf": choices},
            "many": {"type": "array", "items": {"anyOf": choices}},
        }
        form = _form(
            {
                "type": "object",
                "properties": {n: {**f, "title": title} for n, f in fields.items()},
            }
        )
        answer: dict[str, FormValue] = {"text": value, "one": "a", "many": ["a", value]}

        assert _shown(describe_answer(form, answer)).splitlines() == [
            f"*{title}*: {value}",
            f"*{title}*: {label}",
            f"*{title}*: {label}, {value}",
        ]


def test_a_problem_shows_the_title_as_the_schema_has_it():
    for title in MARKUP:
        form = _form(_schema({"type": "string", "title": title}, required=True))
        problems = read_form(form, form_id=FORM_ID, state={}, time_zone=None)
        assert isinstance(problems, list)

        shown = show_form_problems(_blocks(form), form_id=FORM_ID, problems=problems)

        text = shown[-1]["elements"][0]["text"]
        assert title in problems[0]
        assert _shown(text) == f":warning: {problems[0]}"


def _messages():
    """Messages with one to three forms, each with a number of fields, some
    with buttons of their own, among other blocks."""
    head = {"type": "section", "block_id": "head"}
    foot = {"type": "context", "elements": []}
    for count in range(1, 4):
        for sizes in product((1, 2), repeat=count):
            for buttons in ((), BUTTONS):
                parts = []
                for n, size in enumerate(sizes, 1):
                    properties = {f"f{i}": {"type": "string"} for i in range(size)}
                    form = _form({"type": "object", "properties": properties})
                    # An ID that starts as another's does is still its own.
                    parts.append(
                        build_form_blocks(
                            form,
                            form_id="q" + "1" * n,
                            field_action_id="value",
                            buttons=buttons,
                        )
                    )
                yield head, parts, foot


def _note(block_id: str, text: str) -> dict:
    return {
        "type": "context",
        "block_id": block_id,
        "elements": [{"type": "mrkdwn", "text": text, "verbatim": True}],
    }


def test_problems_show_right_under_their_form_in_place_of_earlier_ones():
    for head, parts, foot in _messages():
        blocks = [head, *(block for part in parts for block in part), foot]
        before = deepcopy(blocks)
        for n, _ in enumerate(parts):
            form_id = "q" + "1" * (n + 1)
            once = show_form_problems(blocks, form_id=form_id, problems=["a", "b"])
            twice = show_form_problems(once, form_id=form_id, problems=["c"])

            assert blocks == before
            for shown, text in (
                (once, ":warning: a\n:warning: b"),
                (twice, ":warning: c"),
            ):
                told = _note(f"{form_id}.problems", text)
                expected = [
                    [*part, told] if m == n else part for m, part in enumerate(parts)
                ]
                assert shown == [head, *(b for part in expected for b in part), foot]


def test_an_answered_form_becomes_a_receipt_and_the_rest_stays():
    for head, parts, foot in _messages():
        blocks = [head, *(block for part in parts for block in part), foot]
        for n, _ in enumerate(parts):
            form_id = "q" + "1" * (n + 1)
            told = show_form_problems(blocks, form_id=form_id, problems=["a"])
            receipt = _note(f"{form_id}.receipt", "*a*: x")
            expected = [[receipt] if m == n else part for m, part in enumerate(parts)]
            for shown in (blocks, told):
                before = deepcopy(shown)
                replaced = replace_form_blocks(shown, form_id=form_id, receipt="*a*: x")

                assert shown == before
                assert replaced == [head, *(b for p in expected for b in p), foot]


def test_a_receipt_or_problem_too_long_for_slack_is_clipped():
    form = _form(_schema({"type": "string"}))
    for length in (2999, 3000, 3001, 9000):
        text = "x" * length
        receipt = replace_form_blocks(_blocks(form), form_id=FORM_ID, receipt=text)[0]
        problems = show_form_problems(_blocks(form), form_id=FORM_ID, problems=[text])[
            -1
        ]
        for block, whole in ((receipt, text), (problems, f":warning: {text}")):
            shown = block["elements"][0]["text"]
            if len(whole) <= 3000:
                assert shown == whole
            else:
                assert _clipped(shown, 3000)


# --- the parts of a form, each on its own ------------------------------------------

# A value of every kind that JSON has.
JSON: list[object] = [None, True, False, 0, 1, -3, 2.5, "", "a", "1", [], ["a"], {}]
# Limits, low and high.
LIMITS = [(low, high) for low in (None, 0, 1, 3) for high in (None, 1, 3, 9)]


def _field(kind: FieldKind, **given: object) -> FormField:
    base = FormField(name="f", title="Field", kind=kind, required=False)
    return replace(base, **given)


def test_a_number_and_a_count_are_read_as_given_and_nothing_else_is_one():
    for value in JSON:
        assert _number(value) is (value if type(value) in (int, float) else None)
        assert _count(value) is (value if type(value) is int else None)


def test_a_date_is_a_day_of_the_calendar():
    for year, month, day in product((1999, 2000, 2026), range(14), range(33)):
        try:
            date(year, month, day)
        except ValueError:
            there = False
        else:
            there = True
        assert _is_date(f"{year}-{month:02}-{day:02}") is there
    for value in (*JSON, "2026-01-01T00:00:00", "tomorrow"):
        assert not _is_date(value)


def test_a_moment_is_the_same_in_whatever_offset_it_is_written():
    for moment in (0, 1, 951_782_400, 1_796_208_575):
        for hours in (-11, 0, 9, 5.5):
            zone = timezone(timedelta(hours=hours))
            assert _timestamp(datetime.fromtimestamp(moment, zone).isoformat()) == (
                moment
            )
        utc = datetime.fromtimestamp(moment, UTC).isoformat().removesuffix("+00:00")
        assert _timestamp(utc) == _timestamp(f"{utc}Z") == moment
        assert _timestamp(f"{utc}.999Z") == moment
    for value in (*JSON, "2026-13-01T00:00:00Z", "tomorrow"):
        assert _timestamp(value) is None


def test_options_are_checked_by_how_many_there_are_alone():
    for count in (0, 1, 2, 100, 101, 300):
        choices = [FormChoice(value=str(n), label="same") for n in range(count)]
        checked = _checked_choices(choices)
        if 1 <= count <= MAX_FORM_CHOICES:
            assert checked == tuple(choices)
        else:
            assert isinstance(checked, str)
            assert count == 0 or str(count) in checked


# Options as their value and title, and what cannot be one of them.
TITLED = [
    ("a", "A"),
    ("b", ABSENT),
    ("c", ""),
    ("d", 1),
    ("e", " "),
    ("", "Empty"),
    ("", ABSENT),
    (" ", ""),
]
NO_OPTIONS: list[object] = ["a", {}, {"title": "A"}, {"const": 1, "title": "One"}]


def test_a_titled_option_shows_its_title_or_else_its_value():
    for count in range(1, 4):
        for pairs in product(TITLED, repeat=count):
            options: list[object] = [
                {"const": value} | ({} if title is ABSENT else {"title": title})
                for value, title in pairs
            ]
            choices = _titled_choices(options)

            assert isinstance(choices, tuple)
            assert [choice.value for choice in choices] == [v for v, _ in pairs]
            for choice, (value, title) in zip(choices, pairs, strict=True):
                named = title in ("A", "Empty")
                assert choice.label == (title if named else _legible(value))
            for bad, at in product(NO_OPTIONS, range(count + 1)):
                assert isinstance(
                    _titled_choices([*options[:at], bad, *options[at:]]), str
                )
    for value in JSON:
        assert isinstance(_titled_choices(value), str)


# Text with nothing in it to read, and how it is written to be told apart.
BLANK = {"": '""', " ": '" "', "\n": '"\\n"', "\u3000": '"\u3000"'}


def test_text_is_legible_when_there_is_anything_in_it_to_read():
    for blank, text in product(BLANK, ("a", '"', "表", "0")):
        assert not _is_legible(blank)
        assert _legible(blank) == BLANK[blank]
        for legible in (text, blank + text, text + blank):
            assert _is_legible(legible)
            assert _legible(legible) == legible
    for value in (None, True, 1, ["a"], {}):
        assert not _is_legible(value)


def test_every_label_has_something_to_read_and_every_option_can_be_picked():
    # Slack's labels hold at least one character.
    for name, title, values in product(
        ("f", *BLANK), (ABSENT, "", " ", "T"), permutations([*BLANK, "b"], 2)
    ):
        constants = [{"const": value, "title": ""} for value in values]
        fields: list[dict] = [
            {"type": "string", "enum": list(values)},
            {"type": "string", "enum": list(values), "enumNames": ["", "B"]},
            {"type": "string", "oneOf": constants},
            {"type": "array", "items": {"enum": list(values)}},
            {"type": "array", "items": {"anyOf": constants}},
        ]
        for field in fields:
            spec = field | ({} if title is ABSENT else {"title": title})
            form = _form({"type": "object", "properties": {name: spec}})
            [block] = build_form_blocks(
                form, form_id=FORM_ID, field_action_id="value", buttons=()
            )
            options = block["element"]["options"]

            assert block["label"]["text"] == (
                "T" if title == "T" else BLANK.get(name, name)
            )
            assert [option["text"]["text"] for option in options] == [
                BLANK.get(value, value) for value in values
            ]
            for option, value in zip(options, values, strict=True):
                one = field["type"] == "string"
                picked = {"selected_option": option, "selected_options": [option]}
                answer = {name: value if one else [value]}
                assert (
                    read_form(
                        form, form_id=FORM_ID, state=_state(picked), time_zone=None
                    )
                    == answer
                )
                assert describe_answer(form, answer) == (
                    f"*{block['label']['text']}*: {option['text']['text']}"
                )


def test_an_untitled_option_shows_its_name_only_when_every_option_has_one():
    for count in range(1, 4):
        values = ["a", "b", "c"][:count]
        for size in range(4):
            for names in product(["A", "B", "", " ", 1], repeat=size):
                choices = _untitled_choices(values, list(names))

                assert isinstance(choices, tuple)
                assert [choice.value for choice in choices] == values
                whole = size == count and not {"", " ", 1} & set(names)
                assert [choice.label for choice in choices] == (
                    list(names) if whole else values
                )
        assert _untitled_choices(values, None) == _untitled_choices(values, [])
        for bad in (None, 1, ["a"]):
            assert isinstance(_untitled_choices([*values, bad], None), str)


def test_an_array_offers_the_options_that_a_string_does():
    titled = [None, [], "a", [{"const": "a", "title": "A"}, {"const": "b"}], ["a"]]
    untitled = [None, [], "a", ["a", "b"], ["a", 1]]
    for options in titled:
        one = _string_choices({"oneOf": options, "enum": ["z"]})
        assert one == _titled_choices(options)
        assert _array_choices({"anyOf": options, "enum": ["z"]}) == one
    for values in untitled:
        one = _string_choices({"enum": values})
        assert one == _untitled_choices(values, None)
        assert _array_choices({"enum": values}) == one
        named = _string_choices({"enum": values, "enumNames": ["A", "B"]})
        assert named == _untitled_choices(values, ["A", "B"])
    # A string need not be a choice, and an array has nothing else to be.
    assert _string_choices({"type": "string"}) is None
    for items in (*JSON, {"type": "string"}):
        assert isinstance(_array_choices(items), str)


# A schema of each kind, with a default that it takes and how that is kept.
KINDS: list[tuple[FieldKind, dict, object, object]] = [
    ("boolean", {"type": "boolean"}, False, False),
    ("choice", {"type": "string", "enum": ["a", "b"]}, "b", "b"),
    ("choices", {"type": "array", "items": {"enum": ["a", "b"]}}, ["b"], ("b",)),
    ("date", {"type": "string", "format": "date"}, "2026-01-02", "2026-01-02"),
    (
        "date_time",
        {"type": "string", "format": "date-time"},
        "2026-01-02T03:04:05Z",
        "2026-01-02T03:04:05Z",
    ),
    ("text", {"type": "string"}, "a b", "a b"),
    ("number", {"type": "number"}, 1.5, 1.5),
    ("integer", {"type": "integer"}, 2, 2),
]


def test_a_field_is_of_its_kind_with_a_default_of_that_kind_or_none():
    for (kind, spec, default, kept), title, about, required in product(
        KINDS, ("Title", "", 1, None), ("About", 1, None), (False, True)
    ):
        told = {**spec, "title": title, "description": about}
        read = _parse_field("f", {**told, "default": default}, required=required)

        assert isinstance(read, FormField)
        assert (read.name, read.kind, read.required) == ("f", kind, required)
        assert read.title == ("Title" if title == "Title" else "f")
        assert read.description == ("About" if about == "About" else None)
        assert read.default == kept
        for other in (None, {}, [1], ["z"]):
            unread = _parse_field("f", {**told, "default": other}, required=required)
            assert unread == replace(read, default=None)
    for value in (*JSON, {"type": "object"}, {"type": None}):
        assert isinstance(_parse_field("f", value, required=True), str)


def test_a_string_is_a_choice_before_a_date_and_a_date_before_text():
    base = _field("number", title="Kept", required=True, description="Kept too")
    for choice, form in product((False, True), ("date", "date-time", "email", None)):
        spec = {"format": form, "minLength": 1, "maxLength": 9}
        if choice:
            spec["enum"] = ["a"]
        read = _parse_string_field(spec, base)

        assert isinstance(read, FormField)
        kinds = {"date": "date", "date-time": "date_time"}
        assert read.kind == ("choice" if choice else kinds.get(str(form), "text"))
        limits = (1, 9) if read.kind == "text" else (None, None)
        assert (read.min_length, read.max_length) == limits
        assert (read.title, read.required) == ("Kept", True)
        assert read.description == "Kept too"
    assert isinstance(_parse_string_field({"enum": [], "format": "date"}, base), str)


def test_text_is_clipped_only_past_the_limit_and_then_says_so():
    for length, limit in product(range(12), range(1, 9)):
        text = "あいうえおかきくけこさし"[:length]
        clipped = _clip(text, limit)

        assert len(clipped) == min(length, limit)
        if length <= limit:
            assert clipped == text
        else:
            assert clipped.endswith("…")
            assert text.startswith(clipped[:-1])


def test_escaped_text_holds_no_markup_and_reads_as_typed():
    for parts in product([*MARKUP, ""], repeat=2):
        assert _shown(_escape("".join(parts))) == "".join(parts)


def test_mrkdwn_is_clipped_only_past_the_limit_and_never_inside_a_unit():
    # What shows as one thing, so that half of it would show as something else.
    units = ["a", "&amp;", "&lt;", "<@U1>", "<!here>", "<https://a.b|c d>"]
    for parts in product(units, repeat=4):
        text = "".join(parts)
        wholes = ["".join(parts[:count]) for count in range(5)]
        for limit in range(1, len(text) + 2):
            clipped = _clip_mrkdwn(text, limit)

            if len(text) <= limit:
                assert clipped == text
            else:
                # As many units as fit beside the mark that says it was cut.
                fitting = [whole for whole in wholes if len(whole) < limit]
                assert clipped == fitting[-1] + "…", (text, limit)


def test_text_an_option_and_a_button_are_what_slacks_own_library_makes():
    for label, value in product(("Send", "<&>", "表 *b*"), ("0", "accept")):
        text = PlainTextObject(text=label)
        assert _plain_text(label) == text.to_dict()
        assert _option(label, value) == Option(value=value, text=text).to_dict()
        for style in (None, "primary", "danger"):
            button = FormButton(action_id="a", label=label, value=value, style=style)
            made = ButtonElement(text=text, action_id="a", value=value, style=style)
            assert _button(button) == made.to_dict()
    long = _button(FormButton(action_id="a", label="x" * 76, value="v"))
    assert len(long["text"]["text"]) == 75


def test_a_context_block_holds_the_text_as_far_as_slack_takes_it():
    for text in ("a", "*b*\nc", "x" * 3000, "x" * 3001):
        block = _context("id", text)
        made = ContextBlock(
            block_id="id",
            elements=[MarkdownTextObject(text=_clip_mrkdwn(text, 3000), verbatim=True)],
        )
        assert block == made.to_dict()


def test_an_options_value_leads_back_to_its_choice():
    labels = ["A", "x" * 75, "x" * 76, "A"]
    for count in range(1, 5):
        choices = tuple(
            FormChoice(value=str(n) * 200, label=label)
            for n, label in enumerate(labels[:count])
        )
        options = _choice_options(_field("choice", choices=choices))

        assert [choices[int(option["value"])] for option in options] == list(choices)
        for option, choice in zip(options, choices, strict=True):
            assert option["text"]["text"] == _clip(choice.label, 75)


def test_only_one_of_a_thing_is_singular():
    for noun, count in product(("option", "character"), range(120)):
        assert _plural(noun, count) == (noun if count == 1 else f"{noun}s")


def test_a_range_tells_each_limit_once_and_nothing_without_one():
    for low, high in [*LIMITS, (0, 0), (9, 9)]:
        said = _range_text(low, high, "Use", "character")
        given = [limit for limit in (low, high) if limit is not None]
        if not given:
            assert said is None
            continue
        assert said is not None
        assert said.startswith("Use ")
        assert list(map(int, re.findall(r"\d+", said))) == list(dict.fromkeys(given))
        assert said.endswith(f" {_plural('character', given[-1])}.")
        assert ("at least" in said) is (high is None)
        assert ("up to" in said) is (low is None)


def test_a_number_is_written_as_short_as_it_reads_back():
    for value in (0, 1, -3, 2.5, -0.25, 1e-7, 1e15, 10**20, 3.0, -7.0):
        text = _number_text(value)
        assert float(text) == value
        assert ("." in text or "e" in text) is (value != int(value))


def test_a_rule_tells_the_limits_of_the_fields_own_kind():
    for low, high in LIMITS:
        counts = _field("choices", min_items=low, max_items=high, max_length=77)
        assert _rule(counts) == _range_text(low, high, "Choose", "option")
        lengths = _field("text", min_length=low, max_length=high, max_items=77)
        assert _rule(lengths) == _range_text(low, high, "Use", "character")
        for kind, start in (("number", "A number"), ("integer", "A whole number")):
            said = _rule(_field(kind, minimum=low, maximum=high))
            assert said is not None
            assert said.startswith(start)
            given = [limit for limit in (low, high) if limit is not None]
            assert list(map(int, re.findall(r"\d+", said))) == given
    for kind in ("boolean", "choice", "date", "date_time"):
        assert _rule(_field(kind, max_items=1, max_length=1, maximum=1)) is None


def _of_kinds() -> list[FormField]:
    """A field of each kind, with a default and without."""
    fields = []
    for _, spec, default, _ in KINDS:
        for given in ({}, {"default": default}):
            read = _parse_field("f", {**spec, **given}, required=False)
            assert isinstance(read, FormField)
            fields.append(read)
    return fields


def test_an_input_sent_untouched_answers_the_fields_default():
    for form_field in _of_kinds():
        shown = _untouched(_element(form_field))
        read = _read_field(form_field, shown, zone=UTC)

        default = form_field.default
        assert read == (list(default) if isinstance(default, tuple) else default)
        # Nothing answers for a field that is not there.
        assert _read_field(form_field, {}, zone=UTC) is None


def test_a_field_is_an_input_that_says_what_it_asks_for():
    for form_field, required, about in product(
        _of_kinds(), (False, True), (None, "About", "x" * 3000)
    ):
        asked = replace(form_field, required=required, description=about)
        block = _field_block(asked, block_id="b", action_id="a")

        assert (block["type"], block["block_id"]) == ("input", "b")
        assert block["element"] == {"action_id": "a", **_element(form_field)}
        assert block["label"]["text"].startswith("f")
        assert ("required" in block["label"]["text"]) is required
        hint = block.get("hint", {"text": ""})["text"]
        rule = _rule(form_field)
        assert len(hint) <= 2000
        if about is not None:
            assert hint[:5] == about[:5]
        if rule is not None and len(about or "") < 2000:
            assert hint.endswith(rule)
        assert ("hint" in block) is (about is not None or rule is not None)


def _checked(found: object, given: object, fits: bool, rule: str | None) -> None:
    assert found == (given if fits else _Problem(str(rule)))


def test_what_is_picked_or_typed_is_kept_within_the_limits_or_told_them():
    for low, high in LIMITS:
        for size in range(11):
            fits = (low is None or size >= low) and (high is None or size <= high)
            picks = _field("choices", min_items=low, max_items=high)
            _checked(
                _check_count(picks, ["a"] * size), ["a"] * size, fits, _rule(picks)
            )
            typed = _field("text", min_length=low, max_length=high)
            _checked(_check_length(typed, "あ" * size), "あ" * size, fits, _rule(typed))
            for kind in ("number", "integer"):
                number = _field(kind, minimum=low, maximum=high)
                _checked(_check_number(number, str(size)), size, fits, _rule(number))
            half = _field("number", minimum=low, maximum=high)
            above = (low is None or size + 0.5 >= low) and (
                high is None or size + 0.5 <= high
            )
            _checked(_check_number(half, f"{size}.5"), size + 0.5, above, _rule(half))


def test_what_is_no_number_of_the_kind_is_told_what_is():
    for text in ("", "a", "1,000", "nan", "inf", "-inf", "1e999", "1 2"):
        for kind in ("number", "integer"):
            asked = _field(kind, minimum=1)
            assert _check_number(asked, text) == _Problem(str(_rule(asked)))
    for text in ("1.0", "2.5", "1e3"):
        asked = _field("integer")
        assert _check_number(asked, text) == _Problem("A whole number.")
