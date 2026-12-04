from __future__ import annotations

from copy import deepcopy
from datetime import datetime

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
    ("field", "initial"),
    [
        ({"type": "boolean"}, {}),
        ({"type": "boolean", "default": "yes"}, {}),
        (
            {"type": "boolean", "default": True},
            {
                "initial_option": {
                    "text": {"type": "plain_text", "text": "Yes"},
                    "value": "true",
                }
            },
        ),
        (
            {"type": "boolean", "default": False},
            {
                "initial_option": {
                    "text": {"type": "plain_text", "text": "No"},
                    "value": "false",
                }
            },
        ),
        ({"type": "string", "enum": ["a", "b"], "default": "c"}, {}),
        (
            {"type": "string", "enum": ["a", "b"], "default": "b"},
            {
                "initial_option": {
                    "text": {"type": "plain_text", "text": "b"},
                    "value": "1",
                }
            },
        ),
        ({"type": "array", "items": {"enum": ["a", "b"]}, "default": ["c"]}, {}),
        ({"type": "array", "items": {"enum": ["a", "b"]}, "default": []}, {}),
        ({"type": "array", "items": {"enum": ["a", "b"]}, "default": "a"}, {}),
        (
            {
                "type": "array",
                "items": {"enum": ["a", "b", "c"]},
                "default": ["c", "a"],
            },
            {
                "initial_options": [
                    {"text": {"type": "plain_text", "text": "a"}, "value": "0"},
                    {"text": {"type": "plain_text", "text": "c"}, "value": "2"},
                ]
            },
        ),
        ({"type": "string", "format": "date", "default": "2026-13-01"}, {}),
        (
            {"type": "string", "format": "date", "default": "2026-12-23"},
            {"initial_date": "2026-12-23"},
        ),
        ({"type": "string", "format": "date-time", "default": "soon"}, {}),
        ({"type": "string", "format": "date-time", "default": 5}, {}),
        (
            {
                "type": "string",
                "format": "date-time",
                "default": "2026-12-13T21:00:00Z",
            },
            {"initial_date_time": 1797195600},
        ),
        # A date-time without an offset is read as UTC.
        (
            {"type": "string", "format": "date-time", "default": "2026-12-13T21:00:00"},
            {"initial_date_time": 1797195600},
        ),
        (
            {
                "type": "string",
                "format": "date-time",
                "default": "2026-12-14T06:00:00+09:00",
            },
            {"initial_date_time": 1797195600},
        ),
        ({"type": "string", "default": 3}, {}),
        ({"type": "string", "default": "hi"}, {"initial_value": "hi"}),
        ({"type": "integer", "default": "3"}, {}),
        ({"type": "integer", "default": True}, {}),
        ({"type": "integer", "default": 3}, {"initial_value": "3"}),
        ({"type": "number", "default": 2.0}, {"initial_value": "2"}),
        ({"type": "number", "default": 2.5}, {"initial_value": "2.5"}),
    ],
)
def test_a_valid_default_starts_the_field_and_others_are_dropped(field, initial):
    element = _element(_form(_schema(field)))
    shown = {k: v for k, v in element.items() if k.startswith("initial_")}
    assert shown == initial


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


@pytest.mark.parametrize(
    ("field", "press", "answer"),
    [
        ({"type": "boolean"}, lambda e: _pick(e, "Yes"), True),
        ({"type": "boolean"}, lambda e: _pick(e, "No"), False),
        (
            {
                "type": "string",
                "oneOf": [
                    {"const": "high", "title": "High"},
                    {"const": "low", "title": "Low"},
                ],
            },
            lambda e: _pick(e, "Low"),
            "low",
        ),
        (
            {
                "type": "array",
                "items": {
                    "anyOf": [
                        {"const": "x" * 200, "title": "Long"},
                        {"const": "b", "title": "B"},
                    ]
                },
            },
            lambda e: _pick(e, "B", "Long"),
            ["b", "x" * 200],
        ),
        (
            {"type": "string", "format": "date"},
            lambda e: {"type": "datepicker", "selected_date": "2026-12-23"},
            "2026-12-23",
        ),
        (
            {"type": "string", "format": "date-time"},
            lambda e: {"type": "datetimepicker", "selected_date_time": 1797195600},
            "2026-12-13T21:00:00Z",
        ),
        ({"type": "string"}, lambda e: _typed("aa"), "aa"),
        (
            {"type": "string", "minLength": 2, "maxLength": 2},
            lambda e: _typed("aa"),
            "aa",
        ),
        ({"type": "integer"}, lambda e: _typed("42"), 42),
        ({"type": "integer"}, lambda e: _typed("-3"), -3),
        ({"type": "number"}, lambda e: _typed("42"), 42),
        ({"type": "number"}, lambda e: _typed("2.5"), 2.5),
        ({"type": "number", "minimum": 1, "maximum": 10}, lambda e: _typed("10"), 10),
        ({"type": "number", "minimum": 1, "maximum": 10}, lambda e: _typed("1"), 1),
        (
            {
                "type": "array",
                "items": {"enum": ["a", "b", "c"]},
                "minItems": 2,
                "maxItems": 2,
            },
            lambda e: _pick(e, "a", "c"),
            ["a", "c"],
        ),
    ],
)
def test_a_press_reads_the_answer_in_the_schemas_types(field, press, answer):
    form = _form(_schema(field))
    assert read_form(form, form_id=FORM_ID, state=_state(press(_element(form)))) == {
        "f": answer
    }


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
