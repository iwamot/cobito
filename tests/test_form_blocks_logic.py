from __future__ import annotations

from copy import deepcopy
from itertools import product
from typing import Never, cast

from form_samples import MARKUP, as_slack_shows, field_of
from slack_sdk.models.blocks import (
    ButtonElement,
    ContextBlock,
    MarkdownTextObject,
    Option,
    PlainTextObject,
)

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
from cobito._form_schema_logic import FieldKind, Form, FormChoice


def test_text_is_clipped_only_past_the_limit_and_then_says_so():
    for length, limit in product(range(12), range(1, 9)):
        text = "あいうえおかきくけこさし"[:length]
        clipped = _clip(text, limit)

        assert len(clipped) == min(length, limit)
        if length <= limit:
            assert clipped == text
        else:
            assert clipped.endswith("…")
            assert text.startswith(clipped[:-1])


def test_escaped_text_holds_no_markup_and_reads_as_typed():
    for parts in product([*MARKUP, ""], repeat=2):
        assert as_slack_shows(escape("".join(parts))) == "".join(parts)


def test_mrkdwn_is_clipped_only_past_the_limit_and_never_inside_a_unit():
    # What shows as one thing, so that half of it would show as something else.
    units = ["a", "&amp;", "&lt;", "<@U1>", "<!here>", "<https://a.b|c d>"]
    for parts in product(units, repeat=4):
        text = "".join(parts)
        wholes = ["".join(parts[:count]) for count in range(5)]
        for limit in range(1, len(text) + 2):
            clipped = _clip_mrkdwn(text, limit)

            if len(text) <= limit:
                assert clipped == text
            else:
                # As many units as fit beside the mark that says it was cut.
                fitting = [whole for whole in wholes if len(whole) < limit]
                assert clipped == fitting[-1] + "…", (text, limit)


def test_text_an_option_and_a_button_are_what_slacks_own_library_makes():
    for label, value in product(("Send", "<&>", "表 *b*"), ("0", "accept")):
        text = PlainTextObject(text=label)
        assert _plain_text(label) == text.to_dict()
        assert _option(label, value) == Option(value=value, text=text).to_dict()
        for style in (None, "primary", "danger"):
            button = FormButton(action_id="a", label=label, value=value, style=style)
            made = ButtonElement(text=text, action_id="a", value=value, style=style)
            assert _button(button) == made.to_dict()
    long = _button(FormButton(action_id="a", label="x" * 76, value="v"))
    assert len(long["text"]["text"]) == 75


def test_a_context_block_holds_the_text_as_far_as_slack_takes_it():
    for text in ("a", "*b*\nc", "x" * 3000, "x" * 3001):
        block = _context("id", text)
        made = ContextBlock(
            block_id="id",
            elements=[MarkdownTextObject(text=_clip_mrkdwn(text, 3000), verbatim=True)],
        )
        assert block == made.to_dict()


def test_an_options_value_leads_back_to_its_choice():
    labels = ["A", "x" * 75, "x" * 76, "A"]
    for count in range(1, 5):
        choices = tuple(
            FormChoice(value=str(n) * 200, label=label)
            for n, label in enumerate(labels[:count])
        )
        options = _choice_options(field_of("choice", choices=choices))

        assert [choices[int(option["value"])] for option in options] == list(choices)
        for option, choice in zip(options, choices, strict=True):
            assert option["text"]["text"] == _clip(choice.label, 75)


def test_only_one_of_a_thing_is_singular():
    assert _plural("option", 1) == "option"
    for count in (0, 2, 11, 21, 101):
        assert _plural("option", count) == "options"


# What a range of counts is said as, for the ways it can be bounded.
RANGES: list[tuple[int | None, int | None, str]] = [
    (None, None, ""),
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


def test_a_range_tells_the_limits_there_are():
    for low, high, words in RANGES:
        said = f"Use {words.format('character')}." if words else ""
        assert _range_text(low, high, "Use", "character") == said


def test_a_number_is_written_as_short_as_it_reads_back():
    for value in (0, 1, -3, 2.5, -0.25, 1e-7, 1e15, 10**20, 3.0, -7.0):
        text = number_text(value)
        assert float(text) == value
        assert ("." in text or "e" in text) is (value != int(value))


def test_a_rule_tells_what_the_fields_own_kind_accepts():
    limits: dict[str, object] = {
        "min_items": 2,
        "min_length": 3,
        "minimum": -1.5,
        "maximum": 10.0,
    }
    for kind, only, said in (
        ("choices", "min_items", "Choose at least 2 options."),
        ("text", "min_length", "Use at least 3 characters."),
        ("number", "minimum", "A number of at least -1.5."),
        ("number", "maximum", "A number of at most 10."),
        ("integer", "maximum", "A whole number of at most 10."),
    ):
        assert rule(field_of(kind, **{only: limits[only]})) == said
    for kind, said in (("number", "A number"), ("integer", "A whole number")):
        assert rule(field_of(kind, **limits)) == f"{said} from -1.5 to 10."
        assert rule(field_of(kind)) == f"{said}."
    for kind in ("choices", "text"):
        assert rule(field_of(kind)) == ""
    for kind in ("boolean", "choice", "date", "date_time"):
        assert rule(field_of(kind, **limits)) == ""


CHOICES = tuple(FormChoice(value, value.upper()) for value in "abc")
[A, B, C] = _choice_options(field_of("choice", choices=CHOICES))

# Each kind of field with a default, the input it is, and how that starts.
STARTED: list[tuple[FieldKind, object, str, dict]] = [
    ("boolean", True, "radio_buttons", {"initial_option": _option("Yes", "true")}),
    ("boolean", False, "radio_buttons", {"initial_option": _option("No", "false")}),
    ("choice", "b", "static_select", {"initial_option": B}),
    # A select shows its options in its own order, each once.
    ("choices", ("c", "a", "a"), "multi_static_select", {"initial_options": [A, C]}),
    ("choices", (), "multi_static_select", {}),
    ("date", "2026-12-23", "datepicker", {"initial_date": "2026-12-23"}),
    (
        "date_time",
        "2026-12-13T21:00:00Z",
        "datetimepicker",
        {"initial_date_time": 1_797_195_600},
    ),
    ("text", "a <b>", "plain_text_input", {"initial_value": "a <b>"}),
    ("number", 2.5, "plain_text_input", {"initial_value": "2.5"}),
    ("integer", 3.0, "plain_text_input", {"initial_value": "3"}),
]


def test_a_fields_input_starts_at_its_default():
    for kind, default, widget, start in STARTED:
        choices = CHOICES if widget.endswith("static_select") else ()
        for given, starts in ((default, start), (None, {})):
            element = _element(field_of(kind, choices=choices, default=given))
            shown = {k: v for k, v in element.items() if k.startswith("initial_")}
            assert (element["type"], shown) == (widget, starts), (kind, given)
            if choices:
                assert element["options"] == [A, B, C]


def test_slack_is_given_the_limits_it_can_enforce():
    # Slack takes lengths of 0 to 3000 at least and 1 to 3000 at most, and one
    # option at most or more; the rest is checked when it is sent.
    for low, high in product((None, 0, 1, 3000, 3001), repeat=2):
        text = _element(field_of("text", min_length=low, max_length=high))
        assert text.get("min_length") == (low if low != 3001 else None)
        assert text.get("max_length") == (high if high in (1, 3000) else None)
        picks = _element(field_of("choices", min_items=low, max_items=high))
        assert picks.get("max_selected_items") == (high or None)


def test_a_field_is_an_input_that_says_what_it_asks_for():
    whole = "A whole number."
    for title, required, label in (
        ("Count", False, "Count"),
        ("Count", True, "Count (required)"),
        ("t" * 2000, False, "t" * 2000),
        ("t" * 2000, True, "t" * 1999 + "…"),
    ):
        for about, hint in (
            (None, whole),
            ("Tell me.", f"Tell me. {whole}"),
            ("d" * 2000, "d" * 1999 + "…"),
        ):
            asked = field_of(
                "integer", title=title, required=required, description=about
            )
            assert _field_block(asked, block_id="b", action_id="a") == {
                "type": "input",
                "block_id": "b",
                "label": _plain_text(label),
                "element": {"action_id": "a", **_element(asked)},
                "hint": _plain_text(hint),
            }
    # With nothing to say, there is no hint.
    assert "hint" not in _field_block(field_of("date"), block_id="b", action_id="a")


BUTTONS = (
    FormButton(action_id="send", label="Send", value="accept", style="primary"),
    FormButton(action_id="decline", label="Decline", value="decline"),
)


def test_a_form_is_an_input_per_field_in_order_with_its_buttons_under_them():
    kinds: tuple[FieldKind, ...] = ("boolean", "date", "text")
    for count in range(1, 4):
        for asked in product(kinds, repeat=count):
            fields = tuple(field_of(kind) for kind in asked)
            for buttons in ((), BUTTONS[:1], BUTTONS):
                blocks = build_form_blocks(
                    Form(fields), form_id="q1", field_action_id="value", buttons=buttons
                )
                assert blocks[:count] == [
                    _field_block(field, block_id=f"q1.{n}", action_id="value")
                    for n, field in enumerate(fields)
                ]
                under = {
                    "type": "actions",
                    "block_id": "q1.actions",
                    "elements": [_button(button) for button in buttons],
                }
                assert blocks[count:] == ([under] if buttons else [])


def test_a_block_is_a_forms_when_its_id_says_so():
    for block, ours in (
        ({"block_id": "q1.0"}, True),
        ({"block_id": "q1.problems"}, True),
        ({"block_id": "q10.0"}, False),
        ({"block_id": "q1"}, False),
        ({"block_id": "xq1.0"}, False),
        ({"type": "divider"}, False),
        ({"block_id": None}, False),
        ({"block_id": 1}, False),
    ):
        assert _is_of_form(block, "q1") == ours, block


def _messages():
    """Messages with one to three forms, each with a number of fields, some
    with buttons of their own, among other blocks."""
    head = {"type": "section", "block_id": "head"}
    foot = {"type": "context", "elements": []}
    for count in range(1, 4):
        for sizes in product((1, 2), repeat=count):
            for ends in ([], ["actions"]):
                # An ID that starts as another's does is still its own.
                parts = [
                    [
                        {"type": "input", "block_id": f"q{'1' * n}.{end}"}
                        for end in (*range(size), *ends)
                    ]
                    for n, size in enumerate(sizes, 1)
                ]
                yield head, parts, foot


def test_problems_go_at_the_end_of_a_message_without_the_form():
    for blocks in ([], [{"type": "divider"}], [{"block_id": "q2.0"}, {"block_id": 1}]):
        *kept, note = show_form_problems(blocks, form_id="q1", problems=["Too long."])
        assert kept == blocks
        assert note == _note("q1.problems", ":warning: Too long.")


def _note(block_id: str, text: str) -> dict:
    return {
        "type": "context",
        "block_id": block_id,
        "elements": [{"type": "mrkdwn", "text": text, "verbatim": True}],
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
                told = _note(f"{form_id}.problems", text)
                expected = [
                    [*part, told] if m == n else part for m, part in enumerate(parts)
                ]
                assert shown == [head, *(b for part in expected for b in part), foot]


def test_an_answered_form_becomes_a_receipt_and_the_rest_stays():
    for head, parts, foot in _messages():
        blocks = [head, *(block for part in parts for block in part), foot]
        for n, _ in enumerate(parts):
            form_id = "q" + "1" * (n + 1)
            told = [*blocks]
            told.insert(told.index(parts[n][-1]) + 1, _note(f"{form_id}.problems", "a"))
            receipt = _note(f"{form_id}.receipt", "*a*: x")
            expected = [[receipt] if m == n else part for m, part in enumerate(parts)]
            for shown in (blocks, told):
                before = deepcopy(shown)
                replaced = replace_form_blocks(shown, form_id=form_id, receipt="*a*: x")

                assert shown == before
                assert replaced == [head, *(b for p in expected for b in p), foot]


def test_a_problem_shows_whatever_markup_it_holds():
    blocks = [{"type": "input", "block_id": "q1.0"}]
    for title in MARKUP:
        problem = f"{title}: required."
        *_, told = show_form_problems(blocks, form_id="q1", problems=[problem])
        text = told["elements"][0]["text"]
        assert as_slack_shows(text) == f":warning: {problem}"


def test_a_field_of_no_kind_there_is_gets_a_bare_input():
    for unknown, default in product(("x", "Number", "", None), (None, 1, "a", [])):
        kind = cast("Never", unknown)
        assert _plain_input(kind) == {"type": "plain_text_input"}
        assert _element(field_of(kind, default=default)) == _plain_input(kind)
