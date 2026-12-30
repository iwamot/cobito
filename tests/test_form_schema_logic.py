from __future__ import annotations

from datetime import UTC, date, datetime, timedelta, timezone
from itertools import product

from form_samples import LIMITS, field_of

from cobito._form_schema_logic import (
    FieldKind,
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
    parse_form,
    unix_time,
)

# A value of every kind that JSON has.
JSON: list[object] = [
    None,
    True,
    False,
    0,
    1,
    -3,
    2.0,
    2.5,
    "",
    "a",
    "1",
    [],
    ["a"],
    {},
]


ABSENT = object()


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


def _why(refused: Form | ValueError) -> str:
    assert isinstance(refused, ValueError)
    return str(refused)


def test_one_field_that_cannot_be_asked_refuses_the_whole_form_saying_why():
    good = {"type": "string"}
    for (bad, reason), before, after in product(UNASKABLE, range(3), range(3)):
        properties = {
            **{f"before{n}": good for n in range(before)},
            "bad": bad,
            **{f"after{n}": good for n in range(after)},
        }

        refused = parse_form({"type": "object", "properties": properties})
        assert _why(refused) == f"field 'bad': {reason}"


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
        assert _why(parse_form(schema)) == not_an_object
    for properties in ({}, {"properties": {}}, {"properties": None}):
        refused = parse_form({"type": "object", **properties})
        assert _why(refused) == "it asks for no fields"
    for required in ("f", {"f": True}, 1):
        fields = {"f": {"type": "string"}}
        schema = {"type": "object", "properties": fields, "required": required}
        assert _why(parse_form(schema)) == "its required fields are not a list"


def test_a_form_has_the_fields_of_its_schema_in_order_with_those_required():
    names = ("c", "a", "b")
    for needed in product((False, True), repeat=3):
        required = [name for name, need in zip(names, needed, strict=True) if need]
        form = parse_form(
            {
                "type": "object",
                "properties": {name: {"type": "string"} for name in names},
                # A name of no field is left alone.
                "required": [*required, "z"],
            }
        )
        assert isinstance(form, Form)
        assert [field.name for field in form.fields] == list(names)
        assert tuple(field.required for field in form.fields) == needed


def test_a_number_and_a_count_are_read_as_given_and_nothing_else_is_one():
    # A count is an integer as JSON Schema has it: 2.0 is one.
    numbers = {"0": 0, "1": 1, "-3": -3, "2.0": 2, "2.5": None}
    for value in JSON:
        is_number = str(value) in numbers and not isinstance(value, str)
        assert _number(value) is (value if is_number else None)
        count = _count(value)
        assert count == (numbers[str(value)] if is_number else None)
        assert count is None or type(count) is int


def test_a_date_is_a_day_of_the_calendar():
    for year, month, day in product((1999, 2000, 2026), range(14), range(33)):
        try:
            date(year, month, day)
        except ValueError:
            there = False
        else:
            there = True
        assert _is_date(f"{year}-{month:02}-{day:02}") is there
    # Other ways of ISO 8601 to write a day, which Slack does not take.
    others = ("20260101", "2026-W01-1", "2026-001", "2026-01-01T00:00:00")
    for value in (*JSON, *others, "tomorrow"):
        assert not _is_date(value)


def test_a_moment_is_the_same_in_whatever_offset_it_is_written():
    for moment in (10**9, 1_796_208_575, 10**10 - 1):
        for hours in (-11, 0, 9, 5.5):
            zone = timezone(timedelta(hours=hours))
            assert unix_time(datetime.fromtimestamp(moment, zone).isoformat()) == (
                moment
            )
        utc = datetime.fromtimestamp(moment, UTC).isoformat().removesuffix("+00:00")
        assert unix_time(utc) == unix_time(f"{utc}Z") == moment
        assert unix_time(f"{utc}Z".lower()) == moment
        assert unix_time(f"{utc}.999Z") == moment
    for value in (*JSON, "2026-13-01T00:00:00Z", "tomorrow"):
        assert unix_time(value) is None
    # A date alone is its midnight.
    assert unix_time("2026-12-23") == unix_time("2026-12-23T00:00:00Z") == 1_797_984_000
    # Slack's picker takes ten digits and no other number of them.
    for moment in (-(10**9), 0, 10**9 - 1, 10**10):
        assert unix_time(datetime.fromtimestamp(moment, UTC).isoformat()) is None


def test_options_are_checked_by_how_many_there_are_alone():
    for count in (0, 1, 2, 100, 101, 300):
        choices = [FormChoice(value=str(n), label="same") for n in range(count)]
        checked = _checked_choices(choices)
        if 1 <= count <= 100:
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


def test_a_string_and_an_array_have_their_options_where_the_schema_puts_them():
    titled = [{"const": "a", "title": "A"}, {"const": "b", "title": "B"}]
    named = (FormChoice("a", "A"), FormChoice("b", "B"))
    plain = (FormChoice("a", "a"), FormChoice("b", "b"))
    # Titles win over a bare list beside them.
    assert _string_choices({"oneOf": titled, "enum": ["z"]}) == named
    assert _array_choices({"anyOf": titled, "enum": ["z"]}) == named
    assert _string_choices({"enum": ["a", "b"], "enumNames": ["A", "B"]}) == named
    for options in ({"enum": ["a", "b"]}, {"enum": ["a", "b"], "enumNames": "AB"}):
        assert _string_choices(options) == plain
        assert _array_choices(options) == plain
    for bad in (None, [], "a", ["a"], [{"title": "A"}]):
        assert isinstance(_string_choices({"oneOf": bad}), str)
        assert isinstance(_array_choices({"anyOf": bad}), str)
    for bad in (None, [], "a", ["a", 1]):
        assert isinstance(_string_choices({"enum": bad}), str)
        assert isinstance(_array_choices({"enum": bad}), str)
    # A string need not be a choice, and an array has nothing else to be.
    assert _string_choices({"type": "string"}) is None
    for items in (*JSON, {"type": "string"}):
        assert isinstance(_array_choices(items), str)


# A schema of each kind.
KINDS: list[tuple[FieldKind, dict]] = [
    ("boolean", {"type": "boolean"}),
    ("choice", {"type": "string", "enum": ["a", "b"]}),
    ("choices", {"type": "array", "items": {"enum": ["a", "b"]}}),
    ("date", {"type": "string", "format": "date"}),
    ("date_time", {"type": "string", "format": "date-time"}),
    ("text", {"type": "string"}),
    ("number", {"type": "number"}),
    ("integer", {"type": "integer"}),
]


def test_a_field_is_of_its_kind_and_named_by_a_title_that_can_be_read():
    for (kind, spec), title, about, required in product(
        KINDS, ("Title", "", 1, None), ("About", 1, None), (False, True)
    ):
        told = {**spec, "title": title, "description": about}
        read = _parse_field("f", told, required=required)

        assert isinstance(read, FormField)
        assert (read.name, read.kind, read.required) == ("f", kind, required)
        assert read.title == ("Title" if title == "Title" else "f")
        assert read.description == ("About" if about == "About" else None)
    for value in (*JSON, {"type": "object"}, {"type": None}):
        assert isinstance(_parse_field("f", value, required=True), str)
    # A name with nothing to read is quoted.
    unreadable = _parse_field(" ", {"type": "string"}, required=False)
    assert isinstance(unreadable, FormField)
    assert (unreadable.name, unreadable.title) == (" ", '" "')


# Defaults a schema can name, and which of them each kind of field starts with.
DEFAULTS: list[object] = [
    True,
    False,
    0,
    -3,
    2.0,
    2.5,
    "",
    " ",
    "a",
    "c",
    "日本",
    "2026-12-23",
    "2026-02-29",
    "2026-12-23T21:00:00-03:30",
    "2026-13-01T00:00:00Z",
    [],
    ["a"],
    ["c", "a"],
    ["a", "a"],
    ["d"],
    [1],
    [["a"]],
    {"a": 1},
    None,
]
NUMBERS: list[object] = [0, -3, 2.0, 2.5]
STARTS: list[tuple[dict, list[object]]] = [
    ({"type": "boolean"}, [True, False]),
    ({"type": "string", "enum": ["a", "b", "c"]}, ["a", "c"]),
    ({"type": "string", "enum": ["", "日本"]}, ["", "日本"]),
    ({"type": "string", "oneOf": [{"const": "a"}]}, ["a"]),
    (
        {"type": "array", "items": {"enum": ["a", "b", "c"]}},
        [[], ["a"], ["c", "a"], ["a", "a"]],
    ),
    ({"type": "string", "format": "date"}, ["2026-12-23"]),
    (
        {"type": "string", "format": "date-time"},
        ["2026-12-23", "2026-12-23T21:00:00-03:30"],
    ),
    ({"type": "string"}, [d for d in DEFAULTS if isinstance(d, str)]),
    ({"type": "integer"}, NUMBERS),
    ({"type": "number"}, NUMBERS),
]


def test_a_field_starts_with_a_default_it_can_hold_and_else_empty():
    for (spec, starts), default in product(STARTS, DEFAULTS):
        read = _parse_field("f", {**spec, "default": default}, required=False)
        assert isinstance(read, FormField)
        # A bool is no number, though Python has it equal one.
        held = any(type(default) is type(s) and default == s for s in starts)
        kept = tuple(default) if isinstance(default, list) else default
        assert read.default == (kept if held else None), (spec, default)


def test_a_string_is_a_choice_before_a_date_and_a_date_before_text():
    base = field_of("number", title="Kept", required=True, description="Kept too")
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


def test_an_array_is_a_choice_of_several_starting_at_options_it_has():
    base = field_of("text", title="Colors")
    items = {"enum": ["a", "b"]}
    for default, start in (
        (["a"], ("a",)),
        (["b", "a"], ("b", "a")),
        ([], ()),
        (["a", "c"], None),
        (["a", 1], None),
        ("a", None),
        (None, None),
    ):
        for low, high in LIMITS:
            spec = {
                "items": items,
                "minItems": low,
                "maxItems": high,
                "default": default,
            }
            read = _parse_array_field(spec, base)
            assert isinstance(read, FormField)
            assert (read.kind, read.title, read.default) == ("choices", "Colors", start)
            assert (read.min_items, read.max_items) == (low, high)
            assert [choice.value for choice in read.choices] == ["a", "b"]
    for refused in (None, {}, {"enum": []}, {"enum": [1]}):
        assert isinstance(_parse_array_field({"items": refused}, base), str)
