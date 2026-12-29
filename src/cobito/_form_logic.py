"""Pure logic for asking a form in a Slack message and reading the answer.

A form is the flat JSON Schema object that an MCP server's elicitation asks
with (`requestedSchema`), and that an AG-UI interrupt can ask with too
(`responseSchema`). Each field becomes one input block, under which the
caller's buttons sit. Slack sends a button press with the current value of
every input block in the message (`state.values`), so the form is read when
a button is pressed: until then, the person can review and change any field.

Slack's own limits shape what can be asked: a select holds 100 options, and
a number or an email address has no input of its own in a message, so it is
typed as text. A schema that cannot be shown whole is refused with the
reason, rather than asked in part.
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, tzinfo
from typing import Literal, TypeGuard
from zoneinfo import ZoneInfo

FieldKind = Literal[
    "boolean", "choice", "choices", "date", "date_time", "text", "number", "integer"
]

# A field's answer, as JSON Schema types it.
FormValue = bool | int | float | str | list[str]

# The most options a Slack select holds.
MAX_FORM_CHOICES = 100

# Slack's caps on the text of an input block's label and hint, an option's
# label, and a plain-text input's length.
_LABEL_MAX = 2000
_HINT_MAX = 2000
_OPTION_LABEL_MAX = 75
_TEXT_INPUT_MAX = 3000

_REQUIRED_MARK = " (required)"
_YES = "Yes"
_NO = "No"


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


@dataclass(frozen=True)
class FormButton:
    """A button under a form."""

    action_id: str
    label: str
    value: str
    style: Literal["primary", "danger"] | None = None


def parse_form(schema: object) -> Form | str:
    """
    Read a schema as a form that a Slack message can ask.

    Args:
        schema (object): A flat JSON Schema object, such as an MCP
            elicitation's `requestedSchema`.

    Returns:
        Form | str: The form, or why it cannot be asked in a message.
    """
    if not isinstance(schema, Mapping) or schema.get("type") != "object":
        return "the answer it asks for is not an object of fields"
    properties = schema.get("properties")
    if not isinstance(properties, Mapping) or not properties:
        return "it asks for no fields"
    required = schema.get("required") or []
    if not isinstance(required, list):
        return "its required fields are not a list"
    fields: list[FormField] = []
    for name, spec in properties.items():
        parsed = _parse_field(str(name), spec, required=name in required)
        if isinstance(parsed, str):
            return f"field {name!r}: {parsed}"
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
    return f"its type {kind!r} cannot be asked"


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
            default=default if _timestamp(default) is not None else None,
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
    """Read a schema's number, which bool is not."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return value


def _count(value: object) -> int | None:
    """Read a schema's count, which bool is not."""
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def _is_date(value: object) -> bool:
    if not isinstance(value, str):
        return False
    try:
        date.fromisoformat(value)
    except ValueError:
        return False
    return True


def _timestamp(value: object) -> int | None:
    """Read an RFC 3339 date-time as the Unix time Slack's picker takes."""
    if not isinstance(value, str):
        return None
    try:
        moment = datetime.fromisoformat(value)
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return int(moment.timestamp())


def build_form_blocks(
    form: Form,
    *,
    form_id: str,
    field_action_id: str,
    buttons: Sequence[FormButton],
) -> list[dict]:
    """
    Build the blocks that ask a form, its buttons under it.

    Args:
        form (Form): The form.
        form_id (str): Starts the block_id of each of the form's blocks, so
            that several forms can share a message.
        field_action_id (str): The action_id of every field's input. Slack
            sends an action when some inputs change, which the app has to
            acknowledge.
        buttons (Sequence[FormButton]): The buttons that answer the form.
            None given leaves them out, for forms that share the caller's.

    Returns:
        list[dict]: One input block per field, then one actions block when
            there are buttons.
    """
    blocks = [
        _field_block(
            form_field, block_id=f"{form_id}.{index}", action_id=field_action_id
        )
        for index, form_field in enumerate(form.fields)
    ]
    if buttons:
        blocks.append(
            {
                "type": "actions",
                "block_id": f"{form_id}.actions",
                "elements": [_button(button) for button in buttons],
            }
        )
    return blocks


def _field_block(form_field: FormField, *, block_id: str, action_id: str) -> dict:
    label = form_field.title + (_REQUIRED_MARK if form_field.required else "")
    block: dict = {
        "type": "input",
        "block_id": block_id,
        "label": _plain_text(_clip(label, _LABEL_MAX)),
        "element": {"action_id": action_id, **_element(form_field)},
    }
    hint = " ".join(
        text for text in (form_field.description, _rule(form_field)) if text
    )
    if hint:
        block["hint"] = _plain_text(_clip(hint, _HINT_MAX))
    return block


def _element(form_field: FormField) -> dict:
    """Choose the input for a field, started at its default."""
    default = form_field.default
    match form_field.kind:
        case "boolean":
            options = [_option(_YES, "true"), _option(_NO, "false")]
            element: dict = {"type": "radio_buttons", "options": options}
            if isinstance(default, bool):
                element["initial_option"] = options[0 if default else 1]
            return element
        case "choice":
            options = _choice_options(form_field)
            element = {"type": "static_select", "options": options}
            for index, choice in enumerate(form_field.choices):
                if choice.value == default:
                    element["initial_option"] = options[index]
            return element
        case "choices":
            options = _choice_options(form_field)
            element = {"type": "multi_static_select", "options": options}
            if form_field.max_items is not None and form_field.max_items >= 1:
                element["max_selected_items"] = form_field.max_items
            if isinstance(default, tuple) and default:
                element["initial_options"] = [
                    options[index]
                    for index, choice in enumerate(form_field.choices)
                    if choice.value in default
                ]
            return element
        case "date":
            element = {"type": "datepicker"}
            if isinstance(default, str):
                element["initial_date"] = default
            return element
        case "date_time":
            element = {"type": "datetimepicker"}
            timestamp = _timestamp(default)
            if timestamp is not None:
                element["initial_date_time"] = timestamp
            return element
        case "text":
            element = {"type": "plain_text_input"}
            if isinstance(default, str):
                element["initial_value"] = default
            if (
                form_field.max_length is not None
                and 1 <= form_field.max_length <= _TEXT_INPUT_MAX
            ):
                element["max_length"] = form_field.max_length
            if (
                form_field.min_length is not None
                and form_field.min_length <= _TEXT_INPUT_MAX
            ):
                element["min_length"] = form_field.min_length
            return element
        case _:  # "number" | "integer"
            element = {"type": "plain_text_input"}
            if isinstance(default, int | float):
                element["initial_value"] = _number_text(default)
            return element


def _choice_options(form_field: FormField) -> list[dict]:
    # An option's value is its place in the list: Slack caps a value at 150
    # characters, which a schema's value need not fit.
    return [
        _option(_clip(choice.label, _OPTION_LABEL_MAX), str(index))
        for index, choice in enumerate(form_field.choices)
    ]


def _option(label: str, value: str) -> dict:
    return {"text": _plain_text(label), "value": value}


def _button(button: FormButton) -> dict:
    element: dict = {
        "type": "button",
        "action_id": button.action_id,
        "text": _plain_text(_clip(button.label, _OPTION_LABEL_MAX)),
        "value": button.value,
    }
    if button.style is not None:
        element["style"] = button.style
    return element


def _plain_text(text: str) -> dict:
    return {"type": "plain_text", "text": text}


def _clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _escape(text: str) -> str:
    """Write text so that mrkdwn shows it as it is, rather than reading markup."""
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


# What a cut can leave the front half of: an escaped character, which would
# show as its code, or a mention or link, which would show as its ID or URL.
_HALF_WRITTEN = re.compile(r"(?:&[a-z]*|<[^<>]*)\Z")


def _clip_mrkdwn(text: str, limit: int) -> str:
    """Clip mrkdwn as `_clip` does, never inside what is written as one thing."""
    if len(text) <= limit:
        return text
    return _HALF_WRITTEN.sub("", text[: limit - 1]) + "…"


def _rule(form_field: FormField) -> str | None:
    """Say what a field accepts, beyond what its input shows."""
    match form_field.kind:
        case "choices":
            return _range_text(
                form_field.min_items, form_field.max_items, "Choose", "option"
            )
        case "text":
            return _range_text(
                form_field.min_length, form_field.max_length, "Use", "character"
            )
        case "number" | "integer":
            whole = "A whole number" if form_field.kind == "integer" else "A number"
            low, high = form_field.minimum, form_field.maximum
            if low is not None and high is not None:
                return f"{whole} from {_number_text(low)} to {_number_text(high)}."
            if low is not None:
                return f"{whole} of at least {_number_text(low)}."
            if high is not None:
                return f"{whole} of at most {_number_text(high)}."
            return f"{whole}."
    return None


def _range_text(low: int | None, high: int | None, verb: str, noun: str) -> str | None:
    if low is not None and high is not None:
        if low == high:
            return f"{verb} {low} {_plural(noun, low)}."
        return f"{verb} {low} to {high} {_plural(noun, high)}."
    if low is not None:
        return f"{verb} at least {low} {_plural(noun, low)}."
    if high is not None:
        return f"{verb} up to {high} {_plural(noun, high)}."
    return None


def _plural(noun: str, count: int) -> str:
    return noun if count == 1 else noun + "s"


def _number_text(value: float) -> str:
    return str(int(value)) if value.is_integer() else str(value)


def read_form(
    form: Form, *, form_id: str, state: object, time_zone: str | None = None
) -> dict[str, FormValue] | list[str]:
    """
    Read a form's answer from the state a button press carries.

    Every field is checked against its schema: a required field left empty,
    a number that is not one, or a choice, length, or value out of its range
    is a problem, and the answer is not sent until the person fixes it.

    Args:
        form (Form): The form.
        form_id (str): The form_id it was built with.
        state (object): The press's `state` (the payload's `state`).
        time_zone (str | None): The IANA time zone of the person who pressed,
            such as `users.info`'s `tz`. Slack's picker shows a date-time in
            the viewer's own time zone, so the answer is written in theirs,
            with its offset at that moment; UTC when not given.

    Returns:
        dict[str, FormValue] | list[str]: The answer, holding the fields that
            were filled; or the problems, one sentence each.
    """
    values = state.get("values") if isinstance(state, Mapping) else None
    values = values if isinstance(values, Mapping) else {}
    answer: dict[str, FormValue] = {}
    problems: list[str] = []
    for index, form_field in enumerate(form.fields):
        actions = values.get(f"{form_id}.{index}")
        element = (
            next(iter(actions.values()), None)
            if isinstance(actions, Mapping) and actions
            else None
        )
        read = _read_field(
            form_field,
            element if isinstance(element, Mapping) else {},
            zone=UTC if time_zone is None else ZoneInfo(time_zone),
        )
        if isinstance(read, _Problem):
            problems.append(f"{form_field.title}: {read.text}")
        elif read is not None:
            answer[form_field.name] = read
        elif form_field.required:
            problems.append(f"{form_field.title}: required.")
    return problems or answer


@dataclass(frozen=True)
class _Problem:
    text: str


def _read_field(
    form_field: FormField, element: Mapping, *, zone: tzinfo
) -> FormValue | _Problem | None:
    """Read one field's value; None when it was left empty."""
    match form_field.kind:
        case "boolean":
            selected = element.get("selected_option")
            return None if not selected else selected["value"] == "true"
        case "choice":
            selected = element.get("selected_option")
            return (
                None
                if not selected
                else form_field.choices[int(selected["value"])].value
            )
        case "choices":
            selected = element.get("selected_options") or []
            if not selected:
                return None
            chosen = [
                form_field.choices[int(option["value"])].value for option in selected
            ]
            return _check_count(form_field, chosen)
        case "date":
            return element.get("selected_date") or None
        case "date_time":
            moment = element.get("selected_date_time")
            if moment is None:
                return None
            return (
                datetime.fromtimestamp(moment, zone).isoformat().replace("+00:00", "Z")
            )
        case "text":
            text = element.get("value")
            if not text:
                return None
            return _check_length(form_field, text)
        case _:  # "number" | "integer"
            text = element.get("value")
            if not text:
                return None
            return _check_number(form_field, text)


def _check_count(form_field: FormField, chosen: list[str]) -> list[str] | _Problem:
    rule = _range_text(form_field.min_items, form_field.max_items, "Choose", "option")
    low, high = form_field.min_items, form_field.max_items
    if (low is not None and len(chosen) < low) or (
        high is not None and len(chosen) > high
    ):
        return _Problem(str(rule))
    return chosen


def _check_length(form_field: FormField, text: str) -> str | _Problem:
    rule = _range_text(form_field.min_length, form_field.max_length, "Use", "character")
    low, high = form_field.min_length, form_field.max_length
    if (low is not None and len(text) < low) or (high is not None and len(text) > high):
        return _Problem(str(rule))
    return text


def _check_number(form_field: FormField, text: str) -> int | float | _Problem:
    rule = _rule(form_field)
    try:
        number: int | float = int(text)
    except ValueError:
        if form_field.kind == "integer":
            return _Problem(str(rule))
        try:
            number = float(text)
        except ValueError:
            return _Problem(str(rule))
    # An int is finite however long, and may be too long to ask as a float.
    if isinstance(number, float) and not math.isfinite(number):
        return _Problem(str(rule))
    low, high = form_field.minimum, form_field.maximum
    if (low is not None and number < low) or (high is not None and number > high):
        return _Problem(str(rule))
    return number


def describe_answer(form: Form, answer: Mapping[str, FormValue]) -> str:
    """
    Write a form's answer as lines of mrkdwn, for the receipt.

    Titles, labels and values are escaped, so that one holding `<!channel>`
    shows as typed. For a typed `@channel` to notify nobody either, show the
    lines with `verbatim` set, as `replace_form_blocks` does.

    Args:
        form (Form): The form.
        answer (Mapping[str, FormValue]): What `read_form` read.

    Returns:
        str: One `*Title*: value` line per filled field, in the form's order.
    """
    lines: list[str] = []
    for form_field in form.fields:
        if form_field.name not in answer:
            continue
        value = answer[form_field.name]
        labels = {choice.value: choice.label for choice in form_field.choices}
        if isinstance(value, bool):
            shown = _YES if value else _NO
        elif isinstance(value, list):
            shown = ", ".join(labels.get(item, item) for item in value)
        elif isinstance(value, str):
            shown = labels.get(value, value)
        else:
            shown = _number_text(value)
        lines.append(f"*{_escape(form_field.title)}*: {_escape(shown)}")
    return "\n".join(lines)


def replace_form_blocks(
    blocks: Sequence[dict], *, form_id: str, receipt: str
) -> list[dict]:
    """
    Replace a form's blocks with a receipt, once it is answered.

    Args:
        blocks (Sequence[dict]): The message's blocks.
        form_id (str): The form_id the form was built with.
        receipt (str): The receipt, as mrkdwn. Text in it that is to show as
            it is must be escaped already, as `describe_answer`'s is.

    Returns:
        list[dict]: The blocks, the form's own replaced by one context block
            where the form began. Problems shown under it go too.
    """
    prefix = f"{form_id}."
    replaced: list[dict] = []
    placed = False
    for block in blocks:
        block_id = block.get("block_id")
        if isinstance(block_id, str) and block_id.startswith(prefix):
            if not placed:
                replaced.append(_context(f"{form_id}.receipt", receipt))
                placed = True
            continue
        replaced.append(block)
    return replaced


def show_form_problems(
    blocks: Sequence[dict], *, form_id: str, problems: Sequence[str]
) -> list[dict]:
    """
    Show why a form's answer was not sent, under the form.

    Args:
        blocks (Sequence[dict]): The message's blocks.
        form_id (str): The form_id the form was built with.
        problems (Sequence[str]): What `read_form` found, as plain text; it
            is escaped here.

    Returns:
        list[dict]: The blocks, the earlier problems replaced by these after
            the form's last block (its buttons, when it has its own).
    """
    prefix = f"{form_id}."
    problems_id = f"{form_id}.problems"
    kept = [block for block in blocks if block.get("block_id") != problems_id]
    last = max(
        index
        for index, block in enumerate(kept)
        if str(block.get("block_id", "")).startswith(prefix)
    )
    text = "\n".join(f":warning: {_escape(problem)}" for problem in problems)
    return [*kept[: last + 1], _context(problems_id, text), *kept[last + 1 :]]


def _context(block_id: str, text: str) -> dict:
    # Unless told to take the text verbatim, Slack makes a mention of a typed
    # "@here" too, which no escaping stops.
    element = {"type": "mrkdwn", "text": _clip_mrkdwn(text, 3000), "verbatim": True}
    return {"type": "context", "block_id": block_id, "elements": [element]}
