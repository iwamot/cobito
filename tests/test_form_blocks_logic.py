from __future__ import annotations

from typing import Never

import pytest
from form_samples import field_of, field_of_no_kind

from cobito._form_blocks_logic import (
    FormButton,
    _button,
    _choice_options,
    _clip,
    _clip_mrkdwn,
    _context,
    _element,
    _field_block,
    _is_of_form,
    _option,
    _plain_input,
    _plain_text,
    _plural,
    _range_text,
    build_form_blocks,
    escape,
    number_text,
    replace_form_blocks,
    rule,
    show_form_problems,
)
from cobito._form_schema_logic import Form, FormChoice, FormField

SEND = FormButton(action_id="send", label="Send", value="accept", style="primary")
DECLINE = FormButton(action_id="decline", label="Decline", value="decline")
SEND_BLOCK = {
    "type": "button",
    "action_id": "send",
    "text": {"type": "plain_text", "text": "Send"},
    "value": "accept",
    "style": "primary",
}
DECLINE_BLOCK = {
    "type": "button",
    "action_id": "decline",
    "text": {"type": "plain_text", "text": "Decline"},
    "value": "decline",
}
DATE_BLOCK = {
    "type": "input",
    "block_id": "q1.0",
    "label": {"type": "plain_text", "text": "Field"},
    "element": {"type": "datepicker", "action_id": "value"},
}
TEXT_BLOCK = {
    "type": "input",
    "block_id": "q1.1",
    "label": {"type": "plain_text", "text": "Field"},
    "element": {"type": "plain_text_input", "action_id": "value"},
}


@pytest.mark.parametrize(
    ("form", "buttons", "expected"),
    [
        (
            Form((field_of("date"), field_of("text"))),
            (SEND, DECLINE),
            [
                DATE_BLOCK,
                TEXT_BLOCK,
                {
                    "type": "actions",
                    "block_id": "q1.actions",
                    "elements": [SEND_BLOCK, DECLINE_BLOCK],
                },
            ],
        ),
        (
            Form((field_of("date"),)),
            (SEND,),
            [
                DATE_BLOCK,
                {
                    "type": "actions",
                    "block_id": "q1.actions",
                    "elements": [SEND_BLOCK],
                },
            ],
        ),
        # A form that shares the buttons of the caller's.
        (Form((field_of("date"), field_of("text"))), (), [DATE_BLOCK, TEXT_BLOCK]),
    ],
)
def test_build_form_blocks(
    form: Form,
    buttons: tuple[FormButton, ...],
    expected: list[dict],
):
    blocks = build_form_blocks(
        form, form_id="q1", field_action_id="value", buttons=buttons
    )

    assert blocks == expected


@pytest.mark.parametrize(
    ("form_field", "expected"),
    [
        # With nothing to say, there is no hint.
        (
            field_of("date"),
            {
                "type": "input",
                "block_id": "b",
                "label": {"type": "plain_text", "text": "Field"},
                "element": {"type": "datepicker", "action_id": "a"},
            },
        ),
        (
            field_of("date", title="Day", required=True, description="Tell me."),
            {
                "type": "input",
                "block_id": "b",
                "label": {"type": "plain_text", "text": "Day (required)"},
                "element": {"type": "datepicker", "action_id": "a"},
                "hint": {"type": "plain_text", "text": "Tell me."},
            },
        ),
        (
            field_of("integer"),
            {
                "type": "input",
                "block_id": "b",
                "label": {"type": "plain_text", "text": "Field"},
                "element": {"type": "plain_text_input", "action_id": "a"},
                "hint": {"type": "plain_text", "text": "A whole number."},
            },
        ),
        (
            field_of("integer", description="Tell me."),
            {
                "type": "input",
                "block_id": "b",
                "label": {"type": "plain_text", "text": "Field"},
                "element": {"type": "plain_text_input", "action_id": "a"},
                "hint": {"type": "plain_text", "text": "Tell me. A whole number."},
            },
        ),
        # Slack takes 2000 characters of either.
        (
            field_of("date", title="t" * 2000, description="d" * 2000),
            {
                "type": "input",
                "block_id": "b",
                "label": {"type": "plain_text", "text": "t" * 2000},
                "element": {"type": "datepicker", "action_id": "a"},
                "hint": {"type": "plain_text", "text": "d" * 2000},
            },
        ),
        (
            field_of("date", title="t" * 2000, description="d" * 2001, required=True),
            {
                "type": "input",
                "block_id": "b",
                "label": {"type": "plain_text", "text": "t" * 1999 + "…"},
                "element": {"type": "datepicker", "action_id": "a"},
                "hint": {"type": "plain_text", "text": "d" * 1999 + "…"},
            },
        ),
    ],
)
def test_field_block(form_field: FormField, expected: dict):
    assert _field_block(form_field, block_id="b", action_id="a") == expected


CHOICES = (FormChoice("a", "A"), FormChoice("b", "B"), FormChoice("c", "C"))
YES = {"text": {"type": "plain_text", "text": "Yes"}, "value": "true"}
NO = {"text": {"type": "plain_text", "text": "No"}, "value": "false"}
A = {"text": {"type": "plain_text", "text": "A"}, "value": "0"}
B = {"text": {"type": "plain_text", "text": "B"}, "value": "1"}
C = {"text": {"type": "plain_text", "text": "C"}, "value": "2"}


@pytest.mark.parametrize(
    ("form_field", "expected"),
    [
        (field_of("boolean"), {"type": "radio_buttons", "options": [YES, NO]}),
        (
            field_of("boolean", default=True),
            {"type": "radio_buttons", "options": [YES, NO], "initial_option": YES},
        ),
        (
            field_of("boolean", default=False),
            {"type": "radio_buttons", "options": [YES, NO], "initial_option": NO},
        ),
        (
            field_of("choice", choices=CHOICES),
            {"type": "static_select", "options": [A, B, C]},
        ),
        (
            field_of("choice", choices=CHOICES, default="b"),
            {"type": "static_select", "options": [A, B, C], "initial_option": B},
        ),
        (
            field_of("choices", choices=CHOICES),
            {"type": "multi_static_select", "options": [A, B, C]},
        ),
        # A select shows its options in its own order, each once.
        (
            field_of("choices", choices=CHOICES, default=("c", "a", "a")),
            {
                "type": "multi_static_select",
                "options": [A, B, C],
                "initial_options": [A, C],
            },
        ),
        (
            field_of("choices", choices=CHOICES, default=()),
            {"type": "multi_static_select", "options": [A, B, C]},
        ),
        # Slack takes one option at most or more.
        (
            field_of("choices", choices=CHOICES, min_items=1, max_items=0),
            {"type": "multi_static_select", "options": [A, B, C]},
        ),
        (
            field_of("choices", choices=CHOICES, max_items=1),
            {
                "type": "multi_static_select",
                "options": [A, B, C],
                "max_selected_items": 1,
            },
        ),
        (field_of("date"), {"type": "datepicker"}),
        (
            field_of("date", default="2026-12-23"),
            {"type": "datepicker", "initial_date": "2026-12-23"},
        ),
        (field_of("date_time"), {"type": "datetimepicker"}),
        (
            field_of("date_time", default="2026-12-13T21:00:00Z"),
            {"type": "datetimepicker", "initial_date_time": 1_797_195_600},
        ),
        (field_of("text"), {"type": "plain_text_input"}),
        (
            field_of("text", default="a <b>"),
            {"type": "plain_text_input", "initial_value": "a <b>"},
        ),
        # Slack takes lengths of 0 to 3000 at least and 1 to 3000 at most.
        (
            field_of("text", min_length=0, max_length=0),
            {"type": "plain_text_input", "min_length": 0},
        ),
        (
            field_of("text", min_length=1, max_length=1),
            {"type": "plain_text_input", "min_length": 1, "max_length": 1},
        ),
        (
            field_of("text", min_length=3000, max_length=3000),
            {"type": "plain_text_input", "min_length": 3000, "max_length": 3000},
        ),
        (
            field_of("text", min_length=3001, max_length=3001),
            {"type": "plain_text_input"},
        ),
        (field_of("number", minimum=1), {"type": "plain_text_input"}),
        (
            field_of("number", default=2.5),
            {"type": "plain_text_input", "initial_value": "2.5"},
        ),
        (field_of("integer"), {"type": "plain_text_input"}),
        (
            field_of("integer", default=3.0),
            {"type": "plain_text_input", "initial_value": "3"},
        ),
    ],
)
def test_element(form_field: FormField, expected: dict):
    assert _element(form_field) == expected


PLAIN_INPUT = {"type": "plain_text_input"}


@pytest.mark.parametrize(
    "form_field",
    [
        field_of_no_kind("x"),
        field_of_no_kind("Number", default=1),
        field_of_no_kind("", default="a"),
        field_of_no_kind(None, default=[]),
    ],
)
def test_element_of_no_kind_there_is(form_field: FormField):
    assert _element(form_field) == PLAIN_INPUT


@pytest.mark.parametrize("kind", ["x", "Number", "", None])
def test_plain_input(kind: Never):
    assert _plain_input(kind) == PLAIN_INPUT


@pytest.mark.parametrize(
    ("form_field", "expected"),
    [
        (field_of("choice"), []),
        (field_of("choice", choices=CHOICES), [A, B, C]),
        # A value is longer than Slack takes, and labels are the same.
        (
            field_of(
                "choice", choices=(FormChoice("a" * 200, "A"), FormChoice("b", "A"))
            ),
            [
                {"text": {"type": "plain_text", "text": "A"}, "value": "0"},
                {"text": {"type": "plain_text", "text": "A"}, "value": "1"},
            ],
        ),
        # Slack takes 75 characters of a label.
        (
            field_of(
                "choice",
                choices=(FormChoice("a", "x" * 75), FormChoice("b", "x" * 76)),
            ),
            [
                {"text": {"type": "plain_text", "text": "x" * 75}, "value": "0"},
                {"text": {"type": "plain_text", "text": "x" * 74 + "…"}, "value": "1"},
            ],
        ),
    ],
)
def test_choice_options(form_field: FormField, expected: list[dict]):
    assert _choice_options(form_field) == expected


@pytest.mark.parametrize(
    ("label", "value", "expected"),
    [
        (
            "Yes",
            "true",
            {"text": {"type": "plain_text", "text": "Yes"}, "value": "true"},
        ),
        # Plain text has no markup to escape.
        ("<&>", "0", {"text": {"type": "plain_text", "text": "<&>"}, "value": "0"}),
    ],
)
def test_option(label: str, value: str, expected: dict):
    assert _option(label, value) == expected


@pytest.mark.parametrize(
    ("button", "expected"),
    [
        (SEND, SEND_BLOCK),
        (DECLINE, DECLINE_BLOCK),
        (
            FormButton(action_id="a", label="x" * 75, value="v", style="danger"),
            {
                "type": "button",
                "action_id": "a",
                "text": {"type": "plain_text", "text": "x" * 75},
                "value": "v",
                "style": "danger",
            },
        ),
        # Slack takes 75 characters of a label.
        (
            FormButton(action_id="a", label="x" * 76, value="v"),
            {
                "type": "button",
                "action_id": "a",
                "text": {"type": "plain_text", "text": "x" * 74 + "…"},
                "value": "v",
            },
        ),
    ],
)
def test_button(button: FormButton, expected: dict):
    assert _button(button) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Send", {"type": "plain_text", "text": "Send"}),
        ("表 *b* <&>", {"type": "plain_text", "text": "表 *b* <&>"}),
    ],
)
def test_plain_text(text: str, expected: dict):
    assert _plain_text(text) == expected


@pytest.mark.parametrize(
    ("text", "limit", "expected"),
    [
        ("", 1, ""),
        ("あい", 3, "あい"),
        ("あいう", 3, "あいう"),
        ("あいうえ", 3, "あい…"),
        ("あ", 1, "あ"),
        ("あい", 1, "…"),
    ],
)
def test_clip(text: str, limit: int, expected: str):
    assert _clip(text, limit) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("R&D", "R&amp;D"),
        ("a < b > c", "a &lt; b &gt; c"),
        ("<!channel>", "&lt;!channel&gt;"),
        ("<@U123>", "&lt;@U123&gt;"),
        ("<https://a.example|b>", "&lt;https://a.example|b&gt;"),
        # Typed as it is, so it is to show as it is.
        ("&amp;", "&amp;amp;"),
        ("&lt;!here&gt;", "&amp;lt;!here&amp;gt;"),
        ('it\'s "10%" 表', 'it\'s "10%" 表'),
        ("", ""),
    ],
)
def test_escape(text: str, expected: str):
    assert escape(text) == expected


@pytest.mark.parametrize(
    ("text", "limit", "expected"),
    [
        ("ab", 2, "ab"),
        ("abc", 2, "a…"),
        ("ab", 1, "…"),
        # An escaped character is kept whole or left out.
        ("a&amp;b", 7, "a&amp;b"),
        ("a&amp;bc", 7, "a&amp;…"),
        ("a&amp;b", 6, "a…"),
        ("a&amp;b", 3, "a…"),
        ("&lt;b", 4, "…"),
        ("&lt;&lt;", 7, "&lt;…"),
        # And so is a mention or a link.
        ("a<@U1>bc", 7, "a<@U1>…"),
        ("a<@U1>b", 6, "a…"),
        ("a<!here>", 7, "a…"),
        ("<@U1><!here>", 11, "<@U1>…"),
        ("<https://a.b|c d>e", 17, "…"),
        ("<https://a.b|c d>ef", 18, "<https://a.b|c d>…"),
    ],
)
def test_clip_mrkdwn(text: str, limit: int, expected: str):
    assert _clip_mrkdwn(text, limit) == expected


@pytest.mark.parametrize(
    ("form_field", "expected"),
    [
        (field_of("choices"), ""),
        (field_of("choices", min_items=2), "Choose at least 2 options."),
        (field_of("choices", min_items=1, max_items=3), "Choose 1 to 3 options."),
        (field_of("text"), ""),
        (field_of("text", min_length=3), "Use at least 3 characters."),
        (field_of("text", max_length=9), "Use up to 9 characters."),
        (field_of("number"), "A number."),
        (field_of("number", minimum=-1.5), "A number of at least -1.5."),
        (field_of("number", maximum=10.0), "A number of at most 10."),
        (field_of("number", minimum=-1.5, maximum=10.0), "A number from -1.5 to 10."),
        (field_of("integer"), "A whole number."),
        (field_of("integer", minimum=0), "A whole number of at least 0."),
        (field_of("integer", maximum=0), "A whole number of at most 0."),
        (field_of("integer", minimum=1, maximum=9), "A whole number from 1 to 9."),
        # A limit of another kind is not told.
        (field_of("choices", min_length=3, minimum=1), ""),
        (field_of("text", min_items=2, maximum=1), ""),
        (field_of("number", min_items=2, min_length=3), "A number."),
        (field_of("boolean", min_items=2, min_length=3, minimum=1), ""),
        (field_of("choice", min_items=2, min_length=3, minimum=1), ""),
        (field_of("date", min_items=2, min_length=3, minimum=1), ""),
        (field_of("date_time", min_items=2, min_length=3, minimum=1), ""),
    ],
)
def test_rule(form_field: FormField, expected: str):
    assert rule(form_field) == expected


@pytest.mark.parametrize(
    ("low", "high", "expected"),
    [
        (None, None, ""),
        (0, None, "Use at least 0 characters."),
        (1, None, "Use at least 1 character."),
        (2, None, "Use at least 2 characters."),
        (None, 0, "Use up to 0 characters."),
        (None, 1, "Use up to 1 character."),
        (None, 3, "Use up to 3 characters."),
        (1, 1, "Use 1 character."),
        (2, 2, "Use 2 characters."),
        (0, 1, "Use 0 to 1 character."),
        (2, 3, "Use 2 to 3 characters."),
        pytest.param(
            0,
            10**4300,
            "Use 0 to (a number too long to write) characters.",
            id="to 4301 digits",
        ),
        pytest.param(
            10**4300,
            None,
            "Use at least (a number too long to write) characters.",
            id="from 4301 digits",
        ),
        pytest.param(
            None,
            10**4300,
            "Use up to (a number too long to write) characters.",
            id="up to 4301 digits",
        ),
        pytest.param(
            10**4300,
            10**4300,
            "Use (a number too long to write) characters.",
            id="4301 digits",
        ),
    ],
)
def test_range_text(low: int | None, high: int | None, expected: str):
    assert _range_text(low, high, "Use", "character") == expected


@pytest.mark.parametrize(
    ("count", "expected"),
    [
        (0, "options"),
        (1, "option"),
        (2, "options"),
        (11, "options"),
        (21, "options"),
        (101, "options"),
    ],
)
def test_plural(count: int, expected: str):
    assert _plural("option", count) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (0, "0"),
        (-3, "-3"),
        (3.0, "3"),
        (-7.0, "-7"),
        (2.5, "2.5"),
        (-0.25, "-0.25"),
        (1e-7, "1e-07"),
        (1e15, "1000000000000000"),
        (10**20, "100000000000000000000"),
        # Python writes no more than 4300 digits.
        pytest.param(10**4299, "1" + "0" * 4299, id="4300 digits"),
        pytest.param(10**4300, "(a number too long to write)", id="4301 digits"),
        pytest.param(-(10**5000), "(a number too long to write)", id="-5001 digits"),
        (float("inf"), "inf"),
    ],
)
def test_number_text(value: float, expected: str):
    assert number_text(value) == expected


@pytest.mark.parametrize(
    ("block", "expected"),
    [
        ({"block_id": "q1.0"}, True),
        ({"block_id": "q1.problems"}, True),
        # An ID that starts as the form's does.
        ({"block_id": "q10.0"}, False),
        ({"block_id": "q1"}, False),
        ({"block_id": "xq1.0"}, False),
        ({"type": "divider"}, False),
        ({"block_id": None}, False),
        ({"block_id": 1}, False),
    ],
)
def test_is_of_form(block: dict, expected: bool):
    assert _is_of_form(block, "q1") is expected


HEAD = {"type": "section", "block_id": "head"}
FOOT = {"type": "context", "elements": []}
Q1_0 = {"type": "input", "block_id": "q1.0"}
Q1_1 = {"type": "input", "block_id": "q1.1"}
Q1_ACTIONS = {"type": "actions", "block_id": "q1.actions"}
Q1_OLD_PROBLEMS = {"type": "context", "block_id": "q1.problems", "elements": []}
Q11_0 = {"type": "input", "block_id": "q11.0"}
Q11_PROBLEMS = {"type": "context", "block_id": "q11.problems", "elements": []}
RECEIPT = {
    "type": "context",
    "block_id": "q1.receipt",
    "elements": [{"type": "mrkdwn", "text": "*a*: x", "verbatim": True}],
}


@pytest.mark.parametrize(
    ("blocks", "expected"),
    [
        ([HEAD, Q1_0, FOOT], [HEAD, RECEIPT, FOOT]),
        ([HEAD, Q1_0, Q1_1, Q1_ACTIONS, FOOT], [HEAD, RECEIPT, FOOT]),
        # The problems shown under it go too.
        ([Q1_0, Q1_ACTIONS, Q1_OLD_PROBLEMS, FOOT], [RECEIPT, FOOT]),
        # Another form of the message stays, before it or after.
        (
            [HEAD, Q11_0, Q11_PROBLEMS, Q1_0, Q1_1, FOOT],
            [HEAD, Q11_0, Q11_PROBLEMS, RECEIPT, FOOT],
        ),
        ([Q1_0, Q11_0, FOOT], [RECEIPT, Q11_0, FOOT]),
        # A message without the form.
        ([HEAD, FOOT], [HEAD, FOOT]),
        ([], []),
    ],
)
def test_replace_form_blocks(blocks: list[dict], expected: list[dict]):
    assert replace_form_blocks(blocks, form_id="q1", receipt="*a*: x") == expected


def _note(block_id: str, text: str) -> dict:
    return {
        "type": "context",
        "block_id": block_id,
        "elements": [{"type": "mrkdwn", "text": text, "verbatim": True}],
    }


def _problems(text: str) -> dict:
    return _note("q1.problems", text)


@pytest.mark.parametrize(
    ("blocks", "problems", "expected"),
    [
        (
            [HEAD, Q1_0, Q1_1, FOOT],
            ["A: required."],
            [HEAD, Q1_0, Q1_1, _problems(":warning: A: required."), FOOT],
        ),
        (
            [HEAD, Q1_0, Q1_ACTIONS, FOOT],
            ["A: required.", "B: required."],
            [
                HEAD,
                Q1_0,
                Q1_ACTIONS,
                _problems(":warning: A: required.\n:warning: B: required."),
                FOOT,
            ],
        ),
        # In place of the earlier ones.
        (
            [Q1_0, Q1_OLD_PROBLEMS, FOOT],
            ["A: required."],
            [Q1_0, _problems(":warning: A: required."), FOOT],
        ),
        # Another form keeps its own.
        (
            [Q1_0, Q11_0, Q11_PROBLEMS, FOOT],
            ["A: required."],
            [Q1_0, _problems(":warning: A: required."), Q11_0, Q11_PROBLEMS, FOOT],
        ),
        (
            [Q11_0, Q11_PROBLEMS, Q1_0],
            ["A: required."],
            [Q11_0, Q11_PROBLEMS, Q1_0, _problems(":warning: A: required.")],
        ),
        # A message without the form has them at its end.
        (
            [HEAD, {"block_id": 1}, Q11_0],
            ["A: required."],
            [HEAD, {"block_id": 1}, Q11_0, _problems(":warning: A: required.")],
        ),
        ([], ["A: required."], [_problems(":warning: A: required.")]),
        # A title may hold what mrkdwn reads as markup.
        (
            [Q1_0],
            ["R&D <!channel>: required."],
            [Q1_0, _problems(":warning: R&amp;D &lt;!channel&gt;: required.")],
        ),
    ],
)
def test_show_form_problems(
    blocks: list[dict], problems: list[str], expected: list[dict]
):
    assert show_form_problems(blocks, form_id="q1", problems=problems) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("*b*\nc", _note("id", "*b*\nc")),
        # Slack takes 3000 characters.
        ("x" * 3000, _note("id", "x" * 3000)),
        ("x" * 3001, _note("id", "x" * 2999 + "…")),
        ("x" * 2998 + "&amp;", _note("id", "x" * 2998 + "…")),
    ],
)
def test_context(text: str, expected: dict):
    assert _context("id", text) == expected
