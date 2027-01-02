"""Pure logic for reading a JSON Schema object as a form a Slack message can ask.

A form is the flat JSON Schema object that an MCP server's elicitation asks
with (`requestedSchema`), and that an AG-UI interrupt can ask with too
(`responseSchema`). Slack's own limits shape what can be asked: a select holds
100 options, and a number or an email address has no input of its own in a
message, so it is typed as text. A schema that cannot be shown whole is
refused with the reason, rather than asked in part.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime
from typing import Literal, TypeGuard

FieldKind = Literal[
    "boolean", "choice", "choices", "date", "date_time", "text", "number", "integer"
]
# The most options a Slack select holds.
MAX_FORM_CHOICES = 100
# The least number that Python does not write out, as it has over 4300 digits.
_TOO_LONG = 10**4300


@dataclass(frozen=True)
class FormChoice:
    """One option of a choice field: the value it answers with, and its label."""

    value: str
    label: str


@dataclass(frozen=True)
class FormField:
    """One field of a form, as the schema asks for it."""

    name: str
    title: str
    kind: FieldKind
    required: bool
    description: str | None = None
    choices: tuple[FormChoice, ...] = ()
    min_items: int | None = None
    max_items: int | None = None
    min_length: int | None = None
    max_length: int | None = None
    minimum: float | None = None
    maximum: float | None = None
    # The value to start the field with; None for a field that starts empty.
    default: object = None


@dataclass(frozen=True)
class Form:
    """A form's fields, in the schema's order."""

    fields: tuple[FormField, ...] = field(default_factory=tuple)


def parse_form(schema: object) -> Form | ValueError:
    """
    Read a schema as a form that a Slack message can ask.

    A schema whose `properties` are empty is a form without fields: it asks
    for approval alone, as MCP has it.

    Args:
        schema (object): A flat JSON Schema object, such as an MCP
            elicitation's `requestedSchema`.

    Returns:
        Form | ValueError: The form; or why it cannot be asked in a message,
            as an error returned rather than raised.
    """
    if not isinstance(schema, Mapping) or schema.get("type") != "object":
        return ValueError("the answer it asks for is not an object of fields")
    properties = schema.get("properties")
    if not isinstance(properties, Mapping):
        return ValueError("it does not say which fields it asks for")
    required = schema.get("required") or []
    if not isinstance(required, list):
        return ValueError("its required fields are not a list")
    fields: list[FormField] = []
    for name, spec in properties.items():
        text = name if isinstance(name, str) else _written(name)
        parsed = _parse_field(text, spec, required=name in required)
        if isinstance(parsed, str):
            return ValueError(f"field {_written(name)}: {parsed}")
        fields.append(parsed)
    return Form(fields=tuple(fields))


def _parse_field(name: str, spec: object, *, required: bool) -> FormField | str:
    """Read one property of a form's schema as a field, or say why not."""
    if not isinstance(spec, Mapping):
        return "it is not a schema"
    title = spec.get("title")
    description = spec.get("description")
    # The parts every kind shares; each kind replaces the rest.
    base = FormField(
        name=name,
        title=title if _is_legible(title) else _legible(name),
        kind="text",
        required=required,
        description=description if isinstance(description, str) else None,
    )
    kind = spec.get("type")
    if kind == "boolean":
        default = spec.get("default")
        return replace(
            base,
            kind="boolean",
            default=default if isinstance(default, bool) else None,
        )
    if kind == "string":
        return _parse_string_field(spec, base)
    if kind in ("number", "integer"):
        minimum = _number(spec.get("minimum"))
        maximum = _number(spec.get("maximum"))
        default = _number(spec.get("default"))
        return replace(
            base,
            kind=kind,
            minimum=minimum,
            maximum=maximum,
            default=default,
        )
    if kind == "array":
        return _parse_array_field(spec, base)
    return f"its type {_written(kind)} cannot be asked"


def _written(value: object) -> str:
    """Write a value as Python does, or say that Python cannot."""
    try:
        return repr(value)
    except (ValueError, RecursionError):
        return "(too long to write)"


def _parse_array_field(spec: Mapping, base: FormField) -> FormField | str:
    """Read an array property: a choice of several."""
    choices = _array_choices(spec.get("items"))
    if isinstance(choices, str):
        return choices
    default = spec.get("default")
    values = {choice.value for choice in choices}
    return replace(
        base,
        kind="choices",
        choices=choices,
        min_items=_count(spec.get("minItems")),
        max_items=_count(spec.get("maxItems")),
        default=(
            tuple(default)
            if isinstance(default, list)
            and all(isinstance(value, str) and value in values for value in default)
            else None
        ),
    )


def _parse_string_field(spec: Mapping, base: FormField) -> FormField | str:
    """Read a string property: a choice, a date, or text."""
    default = spec.get("default")
    choices = _string_choices(spec)
    if isinstance(choices, str):
        return choices
    if choices is not None:
        values = {choice.value for choice in choices}
        return replace(
            base,
            kind="choice",
            choices=choices,
            default=default if isinstance(default, str) and default in values else None,
        )
    string_format = spec.get("format")
    if string_format == "date":
        return replace(
            base,
            kind="date",
            default=default if _is_date(default) else None,
        )
    if string_format == "date-time":
        return replace(
            base,
            kind="date_time",
            default=default if unix_time(default) is not None else None,
        )
    return replace(
        base,
        kind="text",
        min_length=_count(spec.get("minLength")),
        max_length=_count(spec.get("maxLength")),
        default=default if isinstance(default, str) else None,
    )


def _string_choices(spec: Mapping) -> tuple[FormChoice, ...] | str | None:
    """Read the options of a single-choice string, if it has them."""
    if "oneOf" in spec:
        return _titled_choices(spec["oneOf"])
    if "enum" not in spec:
        return None
    names = spec.get("enumNames")
    return _untitled_choices(spec["enum"], names if isinstance(names, list) else None)


def _array_choices(items: object) -> tuple[FormChoice, ...] | str:
    """Read the options of a multiple-choice array."""
    if not isinstance(items, Mapping):
        return "its items are not a schema"
    if "anyOf" in items:
        return _titled_choices(items["anyOf"])
    if "enum" in items:
        return _untitled_choices(items["enum"], None)
    return "its items are not a list of options"


def _titled_choices(options: object) -> tuple[FormChoice, ...] | str:
    """Read `[{"const": ..., "title": ...}, ...]` as options."""
    if not isinstance(options, list):
        return "its options are not a list"
    choices: list[FormChoice] = []
    for option in options:
        if not isinstance(option, Mapping) or not isinstance(option.get("const"), str):
            return "an option has no string value"
        title = option.get("title")
        value = option["const"]
        label = title if _is_legible(title) else _legible(value)
        choices.append(FormChoice(value=value, label=label))
    return _checked_choices(choices)


def _untitled_choices(
    values: object, names: list | None
) -> tuple[FormChoice, ...] | str:
    """Read `enum` (and the older `enumNames` beside it) as options."""
    if not isinstance(values, list) or not all(isinstance(v, str) for v in values):
        return "its options are not a list of strings"
    labels = (
        names
        if names is not None
        and len(names) == len(values)
        and all(_is_legible(name) for name in names)
        else [_legible(value) for value in values]
    )
    return _checked_choices(
        [
            FormChoice(value=value, label=label)
            for value, label in zip(values, labels, strict=True)
        ]
    )


def _is_legible(text: object) -> TypeGuard[str]:
    """Tell whether text gives a person something to read."""
    return isinstance(text, str) and bool(text.strip())


def _legible(text: str) -> str:
    """
    Write a value or name as a label to tell it by.

    Slack's labels hold at least one character, and one of spaces alone shows
    as nothing, so text with nothing to read is quoted as JSON.
    """
    return text if _is_legible(text) else json.dumps(text, ensure_ascii=False)


def _checked_choices(choices: list[FormChoice]) -> tuple[FormChoice, ...] | str:
    """Keep options a select can show."""
    if not choices:
        return "it has no options"
    if len(choices) > MAX_FORM_CHOICES:
        return (
            f"it has {len(choices)} options, over the {MAX_FORM_CHOICES} Slack can show"
        )
    return tuple(choices)


def _number(value: object) -> float | None:
    """Read a schema's number, which bool is not, if it can be written out."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return None if is_too_long(value) else value


def is_too_long(number: float) -> bool:
    """Whether a number has more digits than Python writes out."""
    return isinstance(number, int) and abs(number) >= _TOO_LONG


def _count(value: object) -> int | None:
    """Read a schema's count: a whole number, written with a zero fraction or not."""
    number = _number(value)
    return int(number) if number is not None and number.is_integer() else None


def _is_date(value: object) -> bool:
    """Whether a value is a full-date of RFC 3339, the one form Slack takes."""
    if not isinstance(value, str):
        return False
    try:
        return date.fromisoformat(value).isoformat() == value
    except ValueError:
        return False


def unix_time(value: object) -> int | None:
    """Read an RFC 3339 date-time as the Unix time Slack's picker takes, if it does."""
    if not isinstance(value, str):
        return None
    try:
        # RFC 3339 allows a small t and z.
        moment = datetime.fromisoformat(value.upper())
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    timestamp = int(moment.timestamp())
    # Slack documents ten digits: from September 2001 to 2286.
    return timestamp if len(str(timestamp)) == 10 and timestamp > 0 else None
