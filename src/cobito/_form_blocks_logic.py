"""Pure logic for the blocks of a Slack message that asks a form.

Each field becomes one input block, under which the caller's buttons sit.
Slack sends a button press with the current value of every input block in the
message, so until then the person can review and change any field. A press
that leaves something to fix has the problems shown under the form, and one
that answers it has a receipt put in the form's place.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal, Never

from cobito._fields_logic import text_in
from cobito._form_schema_logic import Form, FormField, is_too_long, unix_time

# Slack's caps on the text of an input block's label and hint, an option's
# label, and a plain-text input's length.
_LABEL_MAX = 2000
_HINT_MAX = 2000
_OPTION_LABEL_MAX = 75
_TEXT_INPUT_MAX = 3000
_CONTEXT_TEXT_MAX = 3000
_REQUIRED_MARK = " (required)"
YES = "Yes"
NO = "No"


@dataclass(frozen=True)
class FormButton:
    """A button under a form."""

    action_id: str
    label: str
    value: str
    style: Literal["primary", "danger"] | None = None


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
    hint = " ".join(text for text in (form_field.description, rule(form_field)) if text)
    if hint:
        block["hint"] = _plain_text(_clip(hint, _HINT_MAX))
    return block


def _element(form_field: FormField) -> dict:
    """Choose the input for a field, started at its default."""
    default = form_field.default
    match form_field.kind:
        case "boolean":
            options = [_option(YES, "true"), _option(NO, "false")]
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
            timestamp = unix_time(default)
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
        case "number" | "integer":
            element = {"type": "plain_text_input"}
            if isinstance(default, int | float):
                element["initial_value"] = number_text(default)
            return element
        case unknown:
            return _plain_input(unknown)


def _plain_input(kind: Never) -> dict:
    """
    A bare text input, for a field of none of the kinds there are.

    Taking `Never` has the type checker say when a kind is left out above.
    """
    return {"type": "plain_text_input"}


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


def escape(text: str) -> str:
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


def rule(form_field: FormField) -> str:
    """Say what a field accepts, beyond what its input shows; empty for nothing."""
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
                return f"{whole} from {number_text(low)} to {number_text(high)}."
            if low is not None:
                return f"{whole} of at least {number_text(low)}."
            if high is not None:
                return f"{whole} of at most {number_text(high)}."
            return f"{whole}."
    return ""


def _range_text(low: int | None, high: int | None, verb: str, noun: str) -> str:
    if low is not None and high is not None:
        if low == high:
            return f"{verb} {number_text(low)} {_plural(noun, low)}."
        return (
            f"{verb} {number_text(low)} to {number_text(high)} {_plural(noun, high)}."
        )
    if low is not None:
        return f"{verb} at least {number_text(low)} {_plural(noun, low)}."
    if high is not None:
        return f"{verb} up to {number_text(high)} {_plural(noun, high)}."
    return ""


def _plural(noun: str, count: int) -> str:
    return noun if count == 1 else noun + "s"


def number_text(value: float) -> str:
    """Write a number as a person would, a whole one without a fraction."""
    if is_too_long(value):
        return "(a number too long to write)"
    return str(int(value)) if value.is_integer() else str(value)


def _is_of_form(block: dict, form_id: str) -> bool:
    """Whether a block of a message is one of a form's, or put in its place."""
    return (text_in(block, "block_id") or "").startswith(f"{form_id}.")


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
    replaced: list[dict] = []
    placed = False
    for block in blocks:
        if _is_of_form(block, form_id):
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

    Where the message has nothing of the form, it goes at the end.

    Args:
        blocks (Sequence[dict]): The message's blocks, the form's among them.
        form_id (str): The form_id the form was built with.
        problems (Sequence[str]): What `read_form` found, as plain text; it
            is escaped here.

    Returns:
        list[dict]: The blocks, the earlier problems replaced by these after
            the form's last block (its buttons, when it has its own).
    """
    problems_id = f"{form_id}.problems"
    kept = [block for block in blocks if block.get("block_id") != problems_id]
    last = max(
        (index for index, block in enumerate(kept) if _is_of_form(block, form_id)),
        default=len(kept) - 1,
    )
    text = "\n".join(f":warning: {escape(problem)}" for problem in problems)
    return [*kept[: last + 1], _context(problems_id, text), *kept[last + 1 :]]


def _context(block_id: str, text: str) -> dict:
    # Unless told to take the text verbatim, Slack makes a mention of a typed
    # "@here" too, which no escaping stops.
    element = {
        "type": "mrkdwn",
        "text": _clip_mrkdwn(text, _CONTEXT_TEXT_MAX),
        "verbatim": True,
    }
    return {"type": "context", "block_id": block_id, "elements": [element]}
