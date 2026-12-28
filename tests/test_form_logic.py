from __future__ import annotations

from copy import deepcopy
from datetime import datetime
from itertools import permutations, product
from zoneinfo import ZoneInfo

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


def _element(form: Form, index: int = 0) -> dict:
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
                options = _element(_form(_schema(field)))["options"]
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
            shown = _element(_form(_schema(field)))["options"]
            for option, label in zip(shown, expected, strict=True):
                text = option["text"]["text"]
                if len(str(label)) <= 75:
                    assert text == label
                else:
                    assert _clipped(text, 75)


def test_slack_is_given_the_limits_it_can_enforce():
    counts = (None, True, 2.5, 0, 1, 2, 3000, 3001)
    for low, high in product(counts, repeat=2):
        text = _element(
            _form(
                _schema(
                    _bounded({"type": "string"}, "minLength", low, "maxLength", high)
                )
            )
        )
        picks = _element(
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
        element = _element(form)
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
        options = _element(form)["options"]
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
    options = _element(form)["options"]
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
        if _element(form)["type"] != "plain_text_input":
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
        widget = _element(form)["type"]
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


def _context(block_id: str, text: str) -> dict:
    return {
        "type": "context",
        "block_id": block_id,
        "elements": [{"type": "mrkdwn", "text": text}],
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
                told = _context(f"{form_id}.problems", text)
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
            receipt = _context(f"{form_id}.receipt", "*a*: x")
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
