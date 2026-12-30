"""Pure logic for reading the answer to a form from a button press.

Slack sends a press with what every input of the message holds
(`state.values`). It is read as the schema types it, or as the problems to
fix, and written out for the receipt.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, tzinfo
from typing import Never

from cobito._fields_logic import fields_in, text_in
from cobito._form_blocks_logic import (
    NO,
    YES,
    escape,
    number_text,
    rule,
)
from cobito._form_schema_logic import Form, FormField

# A field's answer, as JSON Schema types it.
FormValue = bool | int | float | str | list[str]


def read_form(
    form: Form, *, form_id: str, state: object, time_zone: tzinfo = UTC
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
        time_zone (tzinfo): The time zone of the person who pressed, such as
            `find_time_zone` finds it by `users.info`'s `tz`. Slack's picker shows a date-time in
            the viewer's own time zone, so the answer is written in theirs,
            with its offset at that moment; UTC when not given.

    Returns:
        dict[str, FormValue] | list[str]: The answer, holding the fields that
            were filled; or the problems, one sentence each.
    """
    answer: dict[str, FormValue] = {}
    problems: list[str] = []
    for index, form_field in enumerate(form.fields):
        read = _read_field(
            form_field,
            _input_in(state, f"{form_id}.{index}"),
            zone=time_zone,
        )
        if isinstance(read, _Problem):
            problems.append(f"{form_field.title}: {read.text}")
        elif read is not None:
            answer[form_field.name] = read
        elif form_field.required:
            problems.append(f"{form_field.title}: required.")
    return problems or answer


def _input_in(state: object, block_id: str) -> Mapping:
    """Give what a press says of a block's one input; empty when it says nothing."""
    inputs = fields_in(fields_in(state, "values"), block_id)
    first = next(iter(inputs.values()), None)
    return first if isinstance(first, Mapping) else {}


@dataclass(frozen=True)
class _Problem:
    text: str


def _read_field(
    form_field: FormField, element: Mapping, *, zone: tzinfo
) -> FormValue | _Problem | None:
    """Read one field's value; None when it was left empty."""
    match form_field.kind:
        case "boolean":
            answer = text_in(element.get("selected_option"), "value")
            return (
                None if answer is None else {"true": True, "false": False}.get(answer)
            )
        case "choice":
            return _chosen(form_field, element.get("selected_option"))
        case "choices":
            chosen = _all_chosen(form_field, element.get("selected_options"))
            return _check_count(form_field, chosen) if chosen else None
        case "date":
            return text_in(element, "selected_date") or None
        case "date_time":
            return _written_moment(element.get("selected_date_time"), zone)
        case "text":
            text = text_in(element, "value")
            if not text:
                return None
            return _check_length(form_field, text)
        case "number" | "integer":
            text = text_in(element, "value")
            if not text:
                return None
            return _check_number(form_field, text)
        case unknown:
            return _nothing_read(unknown)


def _nothing_read(kind: Never) -> None:
    """
    Nothing, for a field of none of the kinds there are, as if left empty.

    Taking `Never` has the type checker say when a kind is left out above.
    """
    return


def _chosen(form_field: FormField, option: object) -> str | None:
    """Give the choice an option stands for, which is sent as its place."""
    places = {str(index): c.value for index, c in enumerate(form_field.choices)}
    return places.get(text_in(option, "value") or "")


def _all_chosen(form_field: FormField, options: object) -> list[str]:
    """Give the choices that options stand for, in the order they were picked."""
    if not isinstance(options, list):
        return []
    chosen = (_chosen(form_field, option) for option in options)
    return [value for value in chosen if value is not None]


def _written_moment(moment: object, zone: tzinfo) -> str | None:
    """Write a Unix time as a date-time of a time zone; None for what is not one."""
    if isinstance(moment, bool) or not isinstance(moment, int):
        return None
    try:
        written = datetime.fromtimestamp(moment, zone).isoformat()
    except (ValueError, OverflowError, OSError):
        return None
    return written.replace("+00:00", "Z")


def _check_count(form_field: FormField, chosen: list[str]) -> list[str] | _Problem:
    if _is_within(len(chosen), form_field.min_items, form_field.max_items):
        return chosen
    return _Problem(rule(form_field))


def _check_length(form_field: FormField, text: str) -> str | _Problem:
    if _is_within(len(text), form_field.min_length, form_field.max_length):
        return text
    return _Problem(rule(form_field))


def _check_number(form_field: FormField, text: str) -> int | float | _Problem:
    number = _typed_number(text, whole=form_field.kind == "integer")
    if number is not None and _is_within(
        number, form_field.minimum, form_field.maximum
    ):
        return number
    return _Problem(rule(form_field))


def _is_within(amount: float, low: float | None, high: float | None) -> bool:
    """Whether an amount is within limits, both inclusive, where there are any."""
    return (low is None or amount >= low) and (high is None or amount <= high)


def _typed_number(text: str, *, whole: bool) -> int | float | None:
    """Read a number as a person types it; None for anything else."""
    # Python's own way to group digits, which int and float would take.
    if "_" in text:
        return None
    try:
        return int(text)
    except ValueError:
        if whole:
            return None
    try:
        number = float(text)
    except ValueError:
        return None
    return number if math.isfinite(number) else None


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
    return "\n".join(
        f"*{escape(form_field.title)}*: "
        f"{escape(_shown_value(form_field, answer[form_field.name]))}"
        for form_field in form.fields
        if form_field.name in answer
    )


def _shown_value(form_field: FormField, value: FormValue) -> str:
    """Write a field's answer as the form shows it, options by their labels."""
    labels = {choice.value: choice.label for choice in form_field.choices}
    if isinstance(value, bool):
        return YES if value else NO
    if isinstance(value, list):
        return ", ".join(labels.get(item, item) for item in value)
    if isinstance(value, str):
        return labels.get(value, value)
    return number_text(value)
