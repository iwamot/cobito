from __future__ import annotations

import pytest

from cobito._form_schema_logic import (
    Form,
    FormChoice,
    FormField,
    _array_choices,
    _checked_choices,
    _count,
    _is_date,
    _is_legible,
    _legible,
    _number,
    _parse_array_field,
    _parse_field,
    _parse_string_field,
    _string_choices,
    _titled_choices,
    _untitled_choices,
    _written,
    is_too_long,
    parse_form,
    unix_time,
)


@pytest.mark.parametrize(
    ("schema", "expected"),
    [
        (
            {
                "type": "object",
                "properties": {
                    "name": {"type": "string", "title": "Your name"},
                    "age": {"type": "integer", "minimum": 0},
                    "ok": {"type": "boolean"},
                },
                # A name of no field is left alone.
                "required": ["ok", "name", "other"],
            },
            Form(
                (
                    FormField("name", "Your name", "text", required=True),
                    FormField("age", "age", "integer", required=False, minimum=0),
                    FormField("ok", "ok", "boolean", required=True),
                )
            ),
        ),
        (
            {"type": "object", "properties": {"b": {"type": "string"}}},
            Form((FormField("b", "b", "text", required=False),)),
        ),
        (
            {
                "type": "object",
                "properties": {"b": {"type": "string"}},
                "required": None,
            },
            Form((FormField("b", "b", "text", required=False),)),
        ),
        # MCP asks for approval alone this way.
        ({"type": "object", "properties": {}}, Form(())),
        ({"type": "object", "properties": {}, "required": []}, Form(())),
    ],
)
def test_parse_form(schema: object, expected: Form):
    assert parse_form(schema) == expected


@pytest.mark.parametrize(
    ("schema", "message"),
    [
        (None, "the answer it asks for is not an object of fields"),
        ("object", "the answer it asks for is not an object of fields"),
        ([], "the answer it asks for is not an object of fields"),
        ({}, "the answer it asks for is not an object of fields"),
        ({"type": "array"}, "the answer it asks for is not an object of fields"),
        (
            {"properties": {"f": {"type": "string"}}},
            "the answer it asks for is not an object of fields",
        ),
        ({"type": "object"}, "it does not say which fields it asks for"),
        (
            {"type": "object", "properties": None},
            "it does not say which fields it asks for",
        ),
        (
            {"type": "object", "properties": []},
            "it does not say which fields it asks for",
        ),
        (
            {
                "type": "object",
                "properties": {"f": {"type": "string"}},
                "required": "f",
            },
            "its required fields are not a list",
        ),
        (
            {
                "type": "object",
                "properties": {"f": {"type": "string"}},
                "required": {"f": True},
            },
            "its required fields are not a list",
        ),
        (
            {"type": "object", "properties": {"f": {"type": "string"}}, "required": 1},
            "its required fields are not a list",
        ),
        # One field that cannot be asked refuses the whole form.
        (
            {"type": "object", "properties": {"bad": {"type": "object"}}},
            "field 'bad': its type 'object' cannot be asked",
        ),
        (
            {
                "type": "object",
                "properties": {
                    "before": {"type": "string"},
                    "bad": {"type": "string", "enum": []},
                    "after": {"type": "string"},
                },
            },
            "field 'bad': it has no options",
        ),
        (
            {"type": "object", "properties": {10**5000: {"type": 1}}},
            "field (too long to write): its type 1 cannot be asked",
        ),
        # The first of them is told.
        (
            {"type": "object", "properties": {"bad": "string", "worse": {}}},
            "field 'bad': it is not a schema",
        ),
    ],
)
def test_parse_form_that_cannot_be_asked(schema: object, message: str):
    refused = parse_form(schema)

    assert isinstance(refused, ValueError)
    assert str(refused) == message


AB = (FormChoice("a", "a"), FormChoice("b", "b"))


@pytest.mark.parametrize(
    ("name", "spec", "required", "expected"),
    [
        (
            "f",
            {"type": "boolean", "title": "Title", "description": "About"},
            True,
            FormField("f", "Title", "boolean", required=True, description="About"),
        ),
        (
            "f",
            {"type": "string", "title": "Title", "description": "About"},
            False,
            FormField("f", "Title", "text", required=False, description="About"),
        ),
        (
            "f",
            {"type": "string", "enum": ["a", "b"]},
            False,
            FormField("f", "f", "choice", required=False, choices=AB),
        ),
        (
            "f",
            {"type": "string", "format": "date"},
            True,
            FormField("f", "f", "date", required=True),
        ),
        (
            "f",
            {"type": "string", "format": "date-time"},
            False,
            FormField("f", "f", "date_time", required=False),
        ),
        (
            "f",
            {"type": "array", "items": {"enum": ["a", "b"]}, "title": "Title"},
            True,
            FormField("f", "Title", "choices", required=True, choices=AB),
        ),
        (
            "f",
            {"type": "number", "minimum": -1.5, "maximum": 10, "default": 2.5},
            False,
            FormField(
                "f",
                "f",
                "number",
                required=False,
                minimum=-1.5,
                maximum=10,
                default=2.5,
            ),
        ),
        (
            "f",
            {"type": "integer", "minimum": "1", "maximum": True, "default": 0},
            False,
            FormField("f", "f", "integer", required=False, default=0),
        ),
        # What is no number, or no boolean, is no default of one.
        (
            "f",
            {"type": "number", "default": True},
            False,
            FormField("f", "f", "number", required=False),
        ),
        (
            "f",
            {"type": "integer", "default": "3"},
            False,
            FormField("f", "f", "integer", required=False),
        ),
        (
            "f",
            {"type": "boolean", "default": True},
            False,
            FormField("f", "f", "boolean", required=False, default=True),
        ),
        (
            "f",
            {"type": "boolean", "default": False},
            False,
            FormField("f", "f", "boolean", required=False, default=False),
        ),
        (
            "f",
            {"type": "boolean", "default": 0},
            False,
            FormField("f", "f", "boolean", required=False),
        ),
        (
            "f",
            {"type": "boolean", "default": "true"},
            False,
            FormField("f", "f", "boolean", required=False),
        ),
        # A title or description that cannot be read is none.
        (
            "f",
            {"type": "string", "title": "", "description": 1},
            False,
            FormField("f", "f", "text", required=False),
        ),
        (
            "f",
            {"type": "string", "title": 1, "description": None},
            False,
            FormField("f", "f", "text", required=False),
        ),
        # So a name with nothing to read is quoted.
        (
            " ",
            {"type": "string"},
            False,
            FormField(" ", '" "', "text", required=False),
        ),
    ],
)
def test_parse_field(name: str, spec: object, required: bool, expected: FormField):
    assert _parse_field(name, spec, required=required) == expected


@pytest.mark.parametrize(
    ("spec", "expected"),
    [
        ("string", "it is not a schema"),
        (None, "it is not a schema"),
        (True, "it is not a schema"),
        (1, "it is not a schema"),
        (["string"], "it is not a schema"),
        ({}, "its type None cannot be asked"),
        ({"type": None}, "its type None cannot be asked"),
        ({"type": "object"}, "its type 'object' cannot be asked"),
        ({"type": ["string", "null"]}, "its type ['string', 'null'] cannot be asked"),
        ({"type": 10**5000}, "its type (too long to write) cannot be asked"),
        ({"type": "string", "oneOf": ["a"]}, "an option has no string value"),
        ({"type": "array"}, "its items are not a schema"),
    ],
)
def test_parse_field_that_cannot_be_asked(spec: object, expected: str):
    assert _parse_field("f", spec, required=False) == expected


BASE = FormField("f", "Kept", "number", required=True, description="Kept too")


@pytest.mark.parametrize(
    ("spec", "expected"),
    [
        (
            {
                "items": {"enum": ["a", "b"]},
                "minItems": 1,
                "maxItems": 2.0,
                "default": ["b", "a"],
            },
            FormField(
                "f",
                "Kept",
                "choices",
                required=True,
                description="Kept too",
                choices=AB,
                min_items=1,
                max_items=2,
                default=("b", "a"),
            ),
        ),
        (
            {"items": {"anyOf": [{"const": "a", "title": "A"}]}, "minItems": 0},
            FormField(
                "f",
                "Kept",
                "choices",
                required=True,
                description="Kept too",
                choices=(FormChoice("a", "A"),),
                min_items=0,
            ),
        ),
        (
            {"items": {"enum": ["a", "b"]}, "minItems": "1", "maxItems": 1.5},
            FormField(
                "f",
                "Kept",
                "choices",
                required=True,
                description="Kept too",
                choices=AB,
            ),
        ),
        ({}, "its items are not a schema"),
        ({"items": {}}, "its items are not a list of options"),
        ({"items": {"enum": []}}, "it has no options"),
        ({"items": {"enum": [1]}}, "its options are not a list of strings"),
    ],
)
def test_parse_array_field(spec: dict, expected: FormField | str):
    assert _parse_array_field(spec, BASE) == expected


@pytest.mark.parametrize(
    ("spec", "expected"),
    [
        ({"items": {"enum": ["a", "b"]}, "default": ["a"]}, ("a",)),
        ({"items": {"enum": ["a", "b"]}, "default": ["b", "a"]}, ("b", "a")),
        ({"items": {"enum": ["a", "b"]}, "default": ["a", "a"]}, ("a", "a")),
        ({"items": {"enum": ["a", "b"]}, "default": []}, ()),
        # One that is no option leaves none.
        ({"items": {"enum": ["a", "b"]}, "default": ["a", "c"]}, None),
        ({"items": {"enum": ["a", "b"]}, "default": ["a", 1]}, None),
        ({"items": {"enum": ["a", "b"]}, "default": [["a"]]}, None),
        ({"items": {"enum": ["a", "b"]}, "default": "a"}, None),
        ({"items": {"enum": ["a", "b"]}, "default": {"a": 1}}, None),
        ({"items": {"enum": ["a", "b"]}, "default": None}, None),
    ],
)
def test_parse_array_field_with_a_default(spec: dict, expected: tuple[str, ...] | None):
    read = _parse_array_field(spec, BASE)

    assert isinstance(read, FormField)
    assert read.default == expected


@pytest.mark.parametrize(
    ("spec", "expected"),
    [
        (
            {"minLength": 1, "maxLength": 9, "default": "a"},
            FormField(
                "f",
                "Kept",
                "text",
                required=True,
                description="Kept too",
                min_length=1,
                max_length=9,
                default="a",
            ),
        ),
        # A format Slack has no input for is text.
        (
            {"format": "email", "minLength": 0, "maxLength": "9"},
            FormField(
                "f",
                "Kept",
                "text",
                required=True,
                description="Kept too",
                min_length=0,
            ),
        ),
        # A date has no length.
        (
            {"format": "date", "minLength": 1, "maxLength": 9},
            FormField("f", "Kept", "date", required=True, description="Kept too"),
        ),
        (
            {"format": "date-time", "minLength": 1, "maxLength": 9},
            FormField("f", "Kept", "date_time", required=True, description="Kept too"),
        ),
        # Options come before a format.
        (
            {"enum": ["a", "b"], "format": "date", "minLength": 1, "maxLength": 9},
            FormField(
                "f",
                "Kept",
                "choice",
                required=True,
                description="Kept too",
                choices=AB,
            ),
        ),
        ({"enum": [], "format": "date"}, "it has no options"),
        ({"oneOf": "a"}, "its options are not a list"),
    ],
)
def test_parse_string_field(spec: dict, expected: FormField | str):
    assert _parse_string_field(spec, BASE) == expected


@pytest.mark.parametrize(
    ("spec", "expected"),
    [
        ({"default": "a"}, "a"),
        ({"default": "日本"}, "日本"),
        ({"default": ""}, ""),
        ({"default": " "}, " "),
        ({"default": 1}, None),
        ({"default": ["a"]}, None),
        ({"default": None}, None),
        ({"enum": ["a", "b"], "default": "b"}, "b"),
        ({"enum": ["", "b"], "default": ""}, ""),
        ({"oneOf": [{"const": "a", "title": "A"}], "default": "a"}, "a"),
        # The label of an option is not its value.
        ({"oneOf": [{"const": "a", "title": "A"}], "default": "A"}, None),
        ({"enum": ["a", "b"], "default": "c"}, None),
        ({"enum": ["a", "b"], "default": ["a"]}, None),
        ({"format": "date", "default": "2026-12-23"}, "2026-12-23"),
        ({"format": "date", "default": "2026-02-29"}, None),
        ({"format": "date", "default": "2026-12-23T21:00:00Z"}, None),
        ({"format": "date", "default": 1}, None),
        (
            {"format": "date-time", "default": "2026-12-23T21:00:00-03:30"},
            "2026-12-23T21:00:00-03:30",
        ),
        ({"format": "date-time", "default": "2026-12-23"}, "2026-12-23"),
        ({"format": "date-time", "default": "2026-13-01T00:00:00Z"}, None),
        ({"format": "date-time", "default": 1_796_208_575}, None),
    ],
)
def test_parse_string_field_with_a_default(spec: dict, expected: str | None):
    read = _parse_string_field(spec, BASE)

    assert isinstance(read, FormField)
    assert read.default == expected


@pytest.mark.parametrize(
    ("spec", "expected"),
    [
        ({"enum": ["a", "b"]}, AB),
        (
            {"enum": ["a", "b"], "enumNames": ["A", "B"]},
            (FormChoice("a", "A"), FormChoice("b", "B")),
        ),
        ({"enum": ["a", "b"], "enumNames": "AB"}, AB),
        # Titles win over a bare list beside them.
        (
            {"oneOf": [{"const": "a", "title": "A"}], "enum": ["z"]},
            (FormChoice("a", "A"),),
        ),
        # A string need not be a choice.
        ({"type": "string"}, None),
        ({"anyOf": [{"const": "a"}]}, None),
        ({"oneOf": None}, "its options are not a list"),
        ({"oneOf": "a"}, "its options are not a list"),
        ({"oneOf": []}, "it has no options"),
        ({"oneOf": [{"title": "A"}]}, "an option has no string value"),
        ({"enum": None}, "its options are not a list of strings"),
        ({"enum": "a"}, "its options are not a list of strings"),
        ({"enum": []}, "it has no options"),
        ({"enum": ["a", 1]}, "its options are not a list of strings"),
    ],
)
def test_string_choices(spec: dict, expected: tuple[FormChoice, ...] | str | None):
    assert _string_choices(spec) == expected


@pytest.mark.parametrize(
    ("items", "expected"),
    [
        ({"enum": ["a", "b"]}, AB),
        # `enumNames` goes with a single choice alone.
        ({"enum": ["a", "b"], "enumNames": ["A", "B"]}, AB),
        # Titles win over a bare list beside them.
        (
            {"anyOf": [{"const": "a", "title": "A"}], "enum": ["z"]},
            (FormChoice("a", "A"),),
        ),
        ({"anyOf": None}, "its options are not a list"),
        ({"anyOf": []}, "it has no options"),
        ({"anyOf": ["a"]}, "an option has no string value"),
        ({"enum": None}, "its options are not a list of strings"),
        ({"enum": []}, "it has no options"),
        ({"enum": ["a", 1]}, "its options are not a list of strings"),
        # An array has nothing else to be.
        ({}, "its items are not a list of options"),
        ({"type": "string"}, "its items are not a list of options"),
        (None, "its items are not a schema"),
        (True, "its items are not a schema"),
        (1, "its items are not a schema"),
        ("a", "its items are not a schema"),
        (["a"], "its items are not a schema"),
    ],
)
def test_array_choices(items: object, expected: tuple[FormChoice, ...] | str):
    assert _array_choices(items) == expected


@pytest.mark.parametrize(
    ("options", "expected"),
    [
        (
            [{"const": "b", "title": "B"}, {"const": "a", "title": "A"}],
            (FormChoice("b", "B"), FormChoice("a", "A")),
        ),
        # One whose title cannot be read shows its value.
        (
            [
                {"const": "a"},
                {"const": "b", "title": ""},
                {"const": "c", "title": " "},
                {"const": "d", "title": 1},
            ],
            (
                FormChoice("a", "a"),
                FormChoice("b", "b"),
                FormChoice("c", "c"),
                FormChoice("d", "d"),
            ),
        ),
        # And a value with nothing to read is quoted.
        (
            [{"const": "", "title": "Empty"}, {"const": ""}, {"const": " "}],
            (FormChoice("", "Empty"), FormChoice("", '""'), FormChoice(" ", '" "')),
        ),
        ([], "it has no options"),
        ([{"const": "a"}, "b"], "an option has no string value"),
        ([{"title": "A"}, {"const": "b"}], "an option has no string value"),
        ([{"const": 1, "title": "One"}], "an option has no string value"),
        ([{}], "an option has no string value"),
        ("a", "its options are not a list"),
        ({"const": "a"}, "its options are not a list"),
        (None, "its options are not a list"),
        (1, "its options are not a list"),
    ],
)
def test_titled_choices(options: object, expected: tuple[FormChoice, ...] | str):
    assert _titled_choices(options) == expected


@pytest.mark.parametrize(
    ("values", "names", "expected"),
    [
        (["a", "b"], None, AB),
        (["a", "b"], ["A", "B"], (FormChoice("a", "A"), FormChoice("b", "B"))),
        # The names show only when every option has one that can be read.
        (["a", "b"], [], AB),
        (["a", "b"], ["A"], AB),
        (["a", "b"], ["A", "B", "C"], AB),
        (["a", "b"], ["A", ""], AB),
        (["a", "b"], [" ", "B"], AB),
        (["a", "b"], ["A", 1], AB),
        (["", "b"], None, (FormChoice("", '""'), FormChoice("b", "b"))),
        ([], None, "it has no options"),
        (["a", None], None, "its options are not a list of strings"),
        (["a", 1], None, "its options are not a list of strings"),
        (["a", ["a"]], None, "its options are not a list of strings"),
        ("ab", None, "its options are not a list of strings"),
        (None, None, "its options are not a list of strings"),
    ],
)
def test_untitled_choices(
    values: object, names: list | None, expected: tuple[FormChoice, ...] | str
):
    assert _untitled_choices(values, names) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("a", True),
        ('"', True),
        ("0", True),
        ("表", True),
        (" a\n", True),
        ("", False),
        (" ", False),
        ("\n", False),
        # A space as wide as a Japanese character.
        ("\u3000", False),
        (None, False),
        (True, False),
        (1, False),
        (["a"], False),
        ({}, False),
    ],
)
def test_is_legible(text: object, expected: bool):
    assert _is_legible(text) is expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("a", "a"),
        ('"', '"'),
        ("表", "表"),
        (" a\n", " a\n"),
        ("", '""'),
        (" ", '" "'),
        ("\n", '"\\n"'),
        ("\u3000", '"\u3000"'),
    ],
)
def test_legible(text: str, expected: str):
    assert _legible(text) == expected


A = FormChoice("a", "same")


@pytest.mark.parametrize(
    ("choices", "expected"),
    [
        ([A], (A,)),
        # Options may look the same.
        ([A, A], (A, A)),
        ([A] * 100, (A,) * 100),
        ([], "it has no options"),
        ([A] * 101, "it has 101 options, over the 100 Slack can show"),
        ([A] * 300, "it has 300 options, over the 100 Slack can show"),
    ],
)
def test_checked_choices(
    choices: list[FormChoice], expected: tuple[FormChoice, ...] | str
):
    assert _checked_choices(choices) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (0, 0),
        (1, 1),
        (-3, -3),
        (2.0, 2.0),
        (2.5, 2.5),
        (True, None),
        (False, None),
        ("1", None),
        (None, None),
        ([1], None),
        ({}, None),
        # Nobody can be told of a limit that Python cannot write out.
        pytest.param(10**4299, 10**4299, id="4300 digits"),
        pytest.param(10**4300, None, id="4301 digits"),
        pytest.param(-(10**5000), None, id="-5001 digits"),
    ],
)
def test_number(value: object, expected: float | None):
    assert _number(value) == expected


@pytest.mark.parametrize(
    ("number", "expected"),
    [
        (0, False),
        (-3, False),
        (2.5, False),
        (float("inf"), False),
        (float("nan"), False),
        # Python writes no more than 4300 digits.
        pytest.param(10**4300 - 1, False, id="4300 digits"),
        pytest.param(10**4300, True, id="4301 digits"),
        pytest.param(1 - 10**4300, False, id="-4300 digits"),
        pytest.param(-(10**4300), True, id="-4301 digits"),
    ],
)
def test_is_too_long(number: float, expected: bool):
    assert is_too_long(number) is expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (None, "None"),
        ("it's", '"it\'s"'),
        (["string", "null"], "['string', 'null']"),
        (1, "1"),
        pytest.param(10**5000, "(too long to write)", id="5001 digits"),
        ([10**5000], "(too long to write)"),
    ],
)
def test_written(value: object, expected: str):
    assert _written(value) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (0, 0),
        (1, 1),
        (-3, -3),
        # A whole number is an integer in JSON Schema, a zero fraction or not.
        (2.0, 2),
        (2.5, None),
        (True, None),
        (False, None),
        ("1", None),
        (None, None),
        ([1], None),
        ({}, None),
    ],
)
def test_count(value: object, expected: int | None):
    count = _count(value)

    assert count == expected
    # As Python has it, 2.0 equals 2.
    assert type(count) is type(expected)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("2026-12-23", True),
        ("2026-01-01", True),
        ("2026-12-31", True),
        ("2026-02-28", True),
        ("2000-02-29", True),
        # No day of the calendar.
        ("2026-02-29", False),
        ("2026-04-31", False),
        ("2026-01-00", False),
        ("2026-01-32", False),
        ("2026-00-01", False),
        ("2026-13-01", False),
        # Other ways of ISO 8601 to write a day, which Slack does not take.
        ("20260101", False),
        ("2026-W01-1", False),
        ("2026-001", False),
        ("2026-01-01T00:00:00", False),
        ("tomorrow", False),
        ("", False),
        (20260101, False),
        (True, False),
        (None, False),
        (["2026-01-01"], False),
        ({}, False),
    ],
)
def test_is_date(value: object, expected: bool):
    assert _is_date(value) is expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        # One moment, in whatever offset it is written.
        ("2026-12-02T10:49:35Z", 1_796_208_575),
        ("2026-12-02T10:49:35+00:00", 1_796_208_575),
        ("2026-12-02T19:49:35+09:00", 1_796_208_575),
        ("2026-12-02T16:19:35+05:30", 1_796_208_575),
        ("2026-12-01T23:49:35-11:00", 1_796_208_575),
        ("2026-12-02t10:49:35z", 1_796_208_575),
        ("2026-12-02T10:49:35.999Z", 1_796_208_575),
        # Without an offset it is in UTC, and a date alone is its midnight.
        ("2026-12-02T10:49:35", 1_796_208_575),
        ("2026-12-23", 1_797_984_000),
        # Slack's picker takes ten digits and no other number of them.
        ("2001-09-09T01:46:39Z", None),
        ("2001-09-09T01:46:40Z", 1_000_000_000),
        ("2286-11-20T17:46:39Z", 9_999_999_999),
        ("2286-11-20T17:46:40Z", None),
        ("1970-01-01T00:00:00Z", None),
        ("1938-04-24T22:13:20Z", None),
        ("2026-13-01T00:00:00Z", None),
        ("tomorrow", None),
        ("1", None),
        ("", None),
        (1_796_208_575, None),
        (2.5, None),
        (True, None),
        (None, None),
        (["2026-12-23"], None),
        ({}, None),
    ],
)
def test_unix_time(value: object, expected: int | None):
    assert unix_time(value) == expected
