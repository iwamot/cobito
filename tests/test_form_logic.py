from __future__ import annotations

from copy import deepcopy
from datetime import datetime
from itertools import permutations, product

import pytest

from cobito import (
    MAX_FORM_CHOICES,
    Form,
    FormButton,
    build_form_blocks,
    describe_answer,
    parse_form,
    read_form,
    replace_form_blocks,
    show_form_problems,
)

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


def _option_value(element: dict, label: str) -> dict:
    """The option a person picks by its label, as Slack sends it back."""
    return next(o for o in element["options"] if o["text"]["text"] == label)


def _state(*elements: dict) -> dict:
    """A press's state, one element per field, shaped as Slack sends it."""
    return {
        "values": {
            f"{FORM_ID}.{index}": {"value": element}
            for index, element in enumerate(elements)
        }
    }


# Empty inputs, as Slack sends a field nobody touched.
EMPTY = {
    "text": {"type": "plain_text_input", "value": None},
    "radio": {"type": "radio_buttons", "selected_option": None},
    "select": {"type": "static_select", "selected_option": None},
    "multi": {"type": "multi_static_select", "selected_options": []},
    "date": {"type": "datepicker", "selected_date": None},
    "date_time": {"type": "datetimepicker", "selected_date_time": None},
}


@pytest.mark.parametrize(
    ("schema", "reason"),
    [
        (None, "the answer it asks for is not an object of fields"),
        ({"type": "array"}, "the answer it asks for is not an object of fields"),
        ({"type": "object"}, "it asks for no fields"),
        ({"type": "object", "properties": {}}, "it asks for no fields"),
        (
            {
                "type": "object",
                "properties": {"f": {"type": "string"}},
                "required": "f",
            },
            "its required fields are not a list",
        ),
        (_schema("string"), "field 'f': it is not a schema"),
        (_schema({"type": "object"}), "field 'f': its type 'object' cannot be asked"),
        (_schema({}), "field 'f': its type None cannot be asked"),
        (
            _schema({"type": "string", "enum": []}),
            "field 'f': it has no options",
        ),
        (
            _schema({"type": "string", "enum": [1, 2]}),
            "field 'f': its options are not a list of strings",
        ),
        (
            _schema({"type": "string", "oneOf": "a"}),
            "field 'f': its options are not a list",
        ),
        (
            _schema({"type": "string", "oneOf": [{"const": 1, "title": "One"}]}),
            "field 'f': an option has no string value",
        ),
        (
            _schema({"type": "string", "enum": [str(i) for i in range(101)]}),
            "field 'f': it has 101 options, over the 100 Slack can show",
        ),
        (_schema({"type": "array"}), "field 'f': its items are not a schema"),
        (
            _schema({"type": "array", "items": {"type": "string"}}),
            "field 'f': its items are not a list of options",
        ),
        (
            _schema(
                {
                    "type": "array",
                    "items": {"anyOf": [{"const": str(i)} for i in range(101)]},
                }
            ),
            "field 'f': it has 101 options, over the 100 Slack can show",
        ),
    ],
)
def test_a_schema_that_cannot_be_shown_whole_is_refused_with_why(schema, reason):
    assert parse_form(schema) == reason


def test_a_select_holds_up_to_the_slack_limit():
    values = [str(i) for i in range(MAX_FORM_CHOICES)]
    form = _form(_schema({"type": "string", "enum": values}))
    assert len(_element(form)["options"]) == MAX_FORM_CHOICES


def test_one_bad_field_refuses_the_whole_form():
    schema = {
        "type": "object",
        "properties": {"ok": {"type": "string"}, "bad": {"type": "object"}},
    }
    assert parse_form(schema) == "field 'bad': its type 'object' cannot be asked"


def test_each_field_kind_gets_its_widget():
    schema = {
        "type": "object",
        "properties": {
            "flag": {"type": "boolean"},
            "one": {"type": "string", "enum": ["a", "b"]},
            "many": {"type": "array", "items": {"enum": ["a", "b"]}},
            "day": {"type": "string", "format": "date"},
            "at": {"type": "string", "format": "date-time"},
            "text": {"type": "string"},
            "email": {"type": "string", "format": "email"},
            "count": {"type": "integer"},
            "ratio": {"type": "number"},
        },
    }
    blocks = _blocks(_form(schema))
    assert [b["type"] for b in blocks] == ["input"] * 9 + ["actions"]
    assert [b["element"]["type"] for b in blocks[:-1]] == [
        "radio_buttons",
        "static_select",
        "multi_static_select",
        "datepicker",
        "datetimepicker",
        "plain_text_input",
        "plain_text_input",
        "plain_text_input",
        "plain_text_input",
    ]
    assert all(b["element"]["action_id"] == "value" for b in blocks[:-1])
    assert [b["block_id"] for b in blocks] == [f"q1.{i}" for i in range(9)] + [
        "q1.actions"
    ]


def test_buttons_sit_under_the_form():
    actions = _blocks(_form(_schema({"type": "string"})))[-1]
    assert actions["elements"] == [
        {
            "type": "button",
            "action_id": "send",
            "text": {"type": "plain_text", "text": "Send"},
            "value": "accept",
            "style": "primary",
        },
        {
            "type": "button",
            "action_id": "decline",
            "text": {"type": "plain_text", "text": "Decline"},
            "value": "decline",
        },
    ]


@pytest.mark.parametrize(
    ("field", "required", "label"),
    [
        ({"type": "string"}, False, "f"),
        ({"type": "string"}, True, "f (required)"),
        ({"type": "string", "title": "Name"}, True, "Name (required)"),
        ({"type": "string", "title": ""}, False, "f"),
        ({"type": "string", "title": 3}, False, "f"),
    ],
)
def test_the_label_names_the_field_and_marks_it_required(field, required, label):
    block = _blocks(_form(_schema(field, required=required)))[0]
    assert block["label"] == {"type": "plain_text", "text": label}


@pytest.mark.parametrize(
    ("field", "hint"),
    [
        ({"type": "string"}, None),
        ({"type": "boolean", "description": "Tell me."}, "Tell me."),
        ({"type": "string", "description": 3}, None),
        ({"type": "string", "minLength": 2}, "Use at least 2 characters."),
        ({"type": "string", "maxLength": 1}, "Use up to 1 character."),
        ({"type": "string", "minLength": 2, "maxLength": 2}, "Use 2 characters."),
        (
            {"type": "string", "minLength": 1, "maxLength": 5, "description": "Name."},
            "Name. Use 1 to 5 characters.",
        ),
        (
            {"type": "array", "items": {"enum": ["a", "b", "c"]}, "minItems": 1},
            "Choose at least 1 option.",
        ),
        (
            {"type": "array", "items": {"enum": ["a", "b", "c"]}, "maxItems": 2},
            "Choose up to 2 options.",
        ),
        ({"type": "array", "items": {"enum": ["a", "b"]}}, None),
        ({"type": "integer"}, "A whole number."),
        ({"type": "number"}, "A number."),
        (
            {"type": "integer", "minimum": 1, "maximum": 10},
            "A whole number from 1 to 10.",
        ),
        ({"type": "number", "minimum": 0.5}, "A number of at least 0.5."),
        ({"type": "number", "maximum": 2.0}, "A number of at most 2."),
        ({"type": "number", "minimum": True}, "A number."),
    ],
)
def test_the_hint_says_what_the_field_accepts(field, hint):
    block = _blocks(_form(_schema(field)))[0]
    assert block.get("hint") == (
        None if hint is None else {"type": "plain_text", "text": hint}
    )


def test_long_text_is_clipped_to_slack_limits():
    field = {
        "type": "string",
        "title": "t" * 2100,
        "description": "d" * 2100,
        "enum": ["v"],
        "enumNames": ["o" * 80],
    }
    block = _blocks(_form(_schema(field)))[0]
    label = block["label"]["text"]
    assert len(label) == 2000
    assert label.endswith("…")
    assert len(block["hint"]["text"]) == 2000
    assert len(block["element"]["options"][0]["text"]["text"]) == 75


@pytest.mark.parametrize(
    ("field", "labels"),
    [
        ({"type": "string", "enum": ["a", "b"]}, ["a", "b"]),
        (
            {"type": "string", "enum": ["a", "b"], "enumNames": ["A", "B"]},
            ["A", "B"],
        ),
        # enumNames that do not line up with enum are not used.
        ({"type": "string", "enum": ["a", "b"], "enumNames": ["A"]}, ["a", "b"]),
        ({"type": "string", "enum": ["a", "b"], "enumNames": ["A", ""]}, ["a", "b"]),
        ({"type": "string", "enum": ["a"], "enumNames": "A"}, ["a"]),
        (
            {"type": "string", "oneOf": [{"const": "a", "title": "A"}, {"const": "b"}]},
            ["A", "b"],
        ),
        (
            {"type": "array", "items": {"anyOf": [{"const": "a", "title": "A"}]}},
            ["A"],
        ),
        ({"type": "array", "items": {"enum": ["a", "b"]}}, ["a", "b"]),
    ],
)
def test_options_show_their_titles(field, labels):
    options = _element(_form(_schema(field)))["options"]
    assert [o["text"]["text"] for o in options] == labels


@pytest.mark.parametrize(
    ("field", "limits"),
    [
        ({"type": "string"}, {}),
        (
            {"type": "string", "minLength": 2, "maxLength": 5},
            {"min_length": 2, "max_length": 5},
        ),
        # Out of what Slack accepts: left to the check at send.
        ({"type": "string", "maxLength": 0}, {}),
        ({"type": "string", "maxLength": 3001}, {}),
        ({"type": "string", "minLength": 3001}, {}),
        ({"type": "string", "minLength": True, "maxLength": 2.5}, {}),
        (
            {"type": "array", "items": {"enum": ["a", "b"]}, "maxItems": 1},
            {"max_selected_items": 1},
        ),
        ({"type": "array", "items": {"enum": ["a", "b"]}, "maxItems": 0}, {}),
        ({"type": "array", "items": {"enum": ["a", "b"]}, "minItems": 1}, {}),
    ],
)
def test_slack_enforces_the_limits_it_can(field, limits):
    element = _element(_form(_schema(field)))
    keys = ("min_length", "max_length", "max_selected_items")
    assert {k: element[k] for k in keys if k in element} == limits


def _pick(element: dict, *labels: str) -> dict:
    """What Slack sends for a select after a person picks these labels."""
    picked = [_option_value(element, label) for label in labels]
    if element["type"] == "multi_static_select":
        return {"type": element["type"], "selected_options": picked}
    return {"type": element["type"], "selected_option": picked[0]}


def _typed(text: str) -> dict:
    return {"type": "plain_text_input", "value": text}


# --- a form sent as it was shown reads back its defaults -------------------------

ABSENT = object()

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


# --- a press reads what was picked ---------------------------------------------


def test_a_press_reads_the_picked_options_in_the_order_they_were_picked():
    for spec, values, rule in FIELDS:
        if values is None:
            continue
        form = _form(_schema(spec))
        element = _element(form)
        options = element["options"]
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
    for label, value in [("Yes", True), ("No", False)]:
        state = _state(_pick(_element(form), label))
        assert read_form(form, form_id=FORM_ID, state=state) == {"f": value}


@pytest.mark.parametrize(
    ("field", "press", "problem"),
    [
        (
            {"type": "string", "minLength": 3},
            _typed("aa"),
            "Use at least 3 characters.",
        ),
        ({"type": "string", "maxLength": 1}, _typed("aa"), "Use up to 1 character."),
        # Past what Slack's own input can enforce.
        (
            {"type": "string", "maxLength": 3001},
            _typed("a" * 3002),
            "Use up to 3001 characters.",
        ),
        ({"type": "integer"}, _typed("2.5"), "A whole number."),
        ({"type": "integer"}, _typed("aa"), "A whole number."),
        ({"type": "number"}, _typed("aa"), "A number."),
        ({"type": "number"}, _typed("nan"), "A number."),
        ({"type": "number"}, _typed("inf"), "A number."),
        (
            {"type": "number", "minimum": 1, "maximum": 10},
            _typed("0"),
            "A number from 1 to 10.",
        ),
        (
            {"type": "number", "minimum": 1, "maximum": 10},
            _typed("10.5"),
            "A number from 1 to 10.",
        ),
        (
            {"type": "integer", "minimum": 0},
            _typed("-1"),
            "A whole number of at least 0.",
        ),
    ],
)
def test_a_value_outside_the_schema_is_a_problem(field, press, problem):
    form = _form(_schema({"title": "Count", **field}))
    assert read_form(form, form_id=FORM_ID, state=_state(press)) == [
        f"Count: {problem}"
    ]


@pytest.mark.parametrize(
    ("picks", "problem"),
    [
        (("a",), "Choose 2 to 3 options."),
        (("a", "b", "c", "d"), "Choose 2 to 3 options."),
    ],
)
def test_a_count_of_options_outside_the_schema_is_a_problem(picks, problem):
    field = {
        "type": "array",
        "title": "Labels",
        "items": {"enum": ["a", "b", "c", "d"]},
        "minItems": 2,
        "maxItems": 3,
    }
    form = _form(_schema(field))
    state = _state(_pick(_element(form), *picks))
    assert read_form(form, form_id=FORM_ID, state=state) == [f"Labels: {problem}"]


@pytest.mark.parametrize(
    ("field", "empty"),
    [
        ({"type": "boolean"}, EMPTY["radio"]),
        ({"type": "string", "enum": ["a"]}, EMPTY["select"]),
        ({"type": "array", "items": {"enum": ["a"]}, "minItems": 1}, EMPTY["multi"]),
        ({"type": "string", "format": "date"}, EMPTY["date"]),
        ({"type": "string", "format": "date-time"}, EMPTY["date_time"]),
        ({"type": "string", "minLength": 1}, EMPTY["text"]),
        ({"type": "string"}, {"type": "plain_text_input", "value": ""}),
        ({"type": "integer"}, EMPTY["text"]),
    ],
)
def test_an_empty_field_is_left_out_or_required(field, empty):
    for required, read in ((False, {}), (True, ["f: required."])):
        form = _form(_schema(field, required=required))
        assert read_form(form, form_id=FORM_ID, state=_state(empty)) == read


@pytest.mark.parametrize(
    "state",
    [
        None,
        {},
        {"values": None},
        {"values": {}},
        {"values": {"q1.0": {}}},
        {"values": {"q1.0": {"value": None}}},
    ],
)
def test_a_press_without_the_fields_reads_them_as_empty(state):
    form = _form(_schema({"type": "string"}, required=True))
    assert read_form(form, form_id=FORM_ID, state=state) == ["f: required."]


def test_every_problem_is_reported_at_once_and_fields_are_matched_by_place():
    schema = {
        "type": "object",
        "properties": {
            "name": {"type": "string", "title": "Name"},
            "count": {"type": "integer", "title": "Count"},
            "ok": {"type": "boolean", "title": "OK"},
        },
        "required": ["name", "ok"],
    }
    form = _form(schema)
    state = _state(EMPTY["text"], _typed("x"), EMPTY["radio"])
    assert read_form(form, form_id=FORM_ID, state=state) == [
        "Name: required.",
        "Count: A whole number.",
        "OK: required.",
    ]
    # Another form's fields in the same message are not read as this one's.
    other = _state(_typed("x"), _typed("1"), _pick(_element(form, 2), "Yes"))
    other = {"values": {k.replace("q1.", "q2."): v for k, v in other["values"].items()}}
    assert read_form(form, form_id=FORM_ID, state=other) == [
        "Name: required.",
        "OK: required.",
    ]


def test_describe_answer_shows_labels_in_form_order():
    schema = {
        "type": "object",
        "properties": {
            "ok": {"type": "boolean", "title": "OK"},
            "skipped": {"type": "string", "title": "Skipped"},
            "one": {
                "type": "string",
                "title": "One",
                "oneOf": [{"const": "h", "title": "High"}],
            },
            "many": {
                "type": "array",
                "title": "Many",
                "items": {
                    "anyOf": [
                        {"const": "a", "title": "A"},
                        {"const": "b", "title": "B"},
                    ]
                },
            },
            "text": {"type": "string", "title": "Text"},
            "count": {"type": "number", "title": "Count"},
            "no": {"type": "boolean", "title": "No"},
        },
    }
    form = _form(schema)
    answer = {
        "no": False,
        "count": 3.0,
        "text": "hi",
        "many": ["b", "a"],
        "one": "h",
        "ok": True,
    }
    assert describe_answer(form, answer).splitlines() == [
        "*OK*: Yes",
        "*One*: High",
        "*Many*: B, A",
        "*Text*: hi",
        "*Count*: 3",
        "*No*: No",
    ]


def _message(form: Form) -> list[dict]:
    """A message holding a section, this form, another form, and a footer."""
    other = build_form_blocks(
        form, form_id="q2", field_action_id="value", buttons=BUTTONS
    )
    section = {
        "type": "section",
        "block_id": "head",
        "text": {"type": "mrkdwn", "text": "asks"},
    }
    footer = {"type": "context", "elements": []}
    return [section, *_blocks(form), *other, footer]


def test_an_answered_form_becomes_a_receipt_and_others_stay():
    form = _form(
        {
            "type": "object",
            "properties": {"a": {"type": "string"}, "b": {"type": "string"}},
        }
    )
    blocks = show_form_problems(
        _message(form), form_id=FORM_ID, problems=["a: required."]
    )
    before = deepcopy(blocks)
    replaced = replace_form_blocks(blocks, form_id=FORM_ID, receipt="*a*: x")
    assert blocks == before
    assert [b.get("block_id") for b in replaced] == [
        "head",
        "q1.receipt",
        "q2.0",
        "q2.1",
        "q2.actions",
        None,
    ]
    assert replaced[1] == {
        "type": "context",
        "block_id": "q1.receipt",
        "elements": [{"type": "mrkdwn", "text": "*a*: x"}],
    }


def test_problems_show_under_the_buttons_and_replace_earlier_ones():
    form = _form(_schema({"type": "string"}))
    blocks = _message(form)
    before = deepcopy(blocks)
    once = show_form_problems(blocks, form_id=FORM_ID, problems=["a", "b"])
    assert blocks == before
    twice = show_form_problems(once, form_id=FORM_ID, problems=["c"])
    ids = [b.get("block_id") for b in twice]
    assert ids == [
        "head",
        "q1.0",
        "q1.actions",
        "q1.problems",
        "q2.0",
        "q2.actions",
        None,
    ]
    assert twice[3]["elements"] == [{"type": "mrkdwn", "text": ":warning: c"}]
    assert once[3]["elements"] == [
        {"type": "mrkdwn", "text": ":warning: a\n:warning: b"}
    ]


@pytest.mark.parametrize(
    ("moment", "time_zone", "answer"),
    [
        # The probe's press: 6:00 AM picked by someone in Tokyo.
        (1797195600, "Asia/Tokyo", "2026-12-14T06:00:00+09:00"),
        (1797195600, None, "2026-12-13T21:00:00Z"),
        (1797195600, "UTC", "2026-12-13T21:00:00Z"),
        # The offset is the one in force at that moment, not today's.
        (1797195600, "America/New_York", "2026-12-13T16:00:00-05:00"),
        (1782907200, "America/New_York", "2026-07-01T08:00:00-04:00"),
    ],
)
def test_a_date_time_is_written_in_the_pressers_time_zone(moment, time_zone, answer):
    form = _form(_schema({"type": "string", "format": "date-time"}))
    state = _state({"type": "datetimepicker", "selected_date_time": moment})
    read = read_form(form, form_id=FORM_ID, state=state, time_zone=time_zone)
    assert read == {"f": answer}
    # Whatever the zone, it is the moment that was picked.
    assert datetime.fromisoformat(answer).timestamp() == moment


def test_forms_can_share_the_callers_buttons():
    form = _form(
        {
            "type": "object",
            "properties": {"a": {"type": "string"}, "b": {"type": "string"}},
        }
    )
    first = build_form_blocks(form, form_id="q1", field_action_id="value", buttons=())
    second = build_form_blocks(form, form_id="q2", field_action_id="value", buttons=())
    shared = {"type": "actions", "block_id": "shared", "elements": []}
    blocks = [*first, *second, shared]
    assert [b["block_id"] for b in blocks] == ["q1.0", "q1.1", "q2.0", "q2.1", "shared"]
    # Each form's problems go under that form.
    shown = show_form_problems(blocks, form_id="q1", problems=["a"])
    shown = show_form_problems(shown, form_id="q2", problems=["b"])
    assert [b["block_id"] for b in shown] == [
        "q1.0",
        "q1.1",
        "q1.problems",
        "q2.0",
        "q2.1",
        "q2.problems",
        "shared",
    ]
    replaced = replace_form_blocks(shown, form_id="q1", receipt="done")
    assert [b["block_id"] for b in replaced] == [
        "q1.receipt",
        "q2.0",
        "q2.1",
        "q2.problems",
        "shared",
    ]
