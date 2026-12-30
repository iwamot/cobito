from __future__ import annotations

import pytest

from cobito._markdown_logic import (
    _ends_in_blank_line,
    note_after_reply,
    open_fence,
    split_point,
)


@pytest.mark.parametrize(
    ("text", "expected"),
    [("The note.", "\n\nThe note."), ("One.\nTwo.", "\n\nOne.\nTwo.")],
)
def test_note_after_reply(text: str, expected: str):
    assert note_after_reply(text) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("", None),
        ("text\n\n| a | b |\n", None),
        # What opens a code block, as CommonMark has it.
        ("```\n", "```"),
        ("```python\ncode\n", "```python"),
        ("``` py\n", "``` py"),
        ("```  \n", "```  "),
        ("````\n", "````"),
        ("   ```\n", "```"),
        ("~~~\n", "~~~"),
        ("~~~~ py\n", "~~~~ py"),
        ("```a~b\n", "```a~b"),
        ("~~~a`b\n", "~~~a`b"),
        ("~~~ ~~~\n", "~~~ ~~~"),
        # What only looks like it does.
        ("``\n", None),
        ("~~\n", None),
        ("    ```\n", None),
        ("x ```\n", None),
        # Backticks after the first ones make it inline code.
        ("```a`b\n", None),
        ("``` `x` ```\n", None),
        # What is in the block, blank lines too.
        ("```\n\n| a | b |\ntext\n", "```"),
        # What closes it: the same character, as many of it or more, alone.
        ("```py\nx\n```\n", None),
        ("```\nx\n`````\n", None),
        ("```\nx\n   ```\n", None),
        ("```\nx\n``` \t\n", None),
        ("~~~\nx\n~~~~\n", None),
        # And what does not.
        ("````\nx\n```\n", "````"),
        ("```\nx\n``\n", "```"),
        ("```\nx\n    ```\n", "```"),
        ("```\nx\n~~~\n", "```"),
        ("~~~\nx\n```\n", "~~~"),
        ("```\nx\n```py\n", "```"),
        ("```\nx\n``` `\n", "```"),
        ("~~~\nx\n~~~ x\n", "~~~"),
        # One block after another.
        ("```\na\n```\ntext\n```py\n", "```py"),
        ("```\na\n```\n```py\nb\n```\n", None),
        # A last line without its line break may still be on its way.
        ("```", None),
        ("text\n```py", None),
        ("```\nx\n```", "```"),
        # Lines may end as Windows has them.
        ("```py\r\nx\r\n", "```py"),
        ("```\r\nx\r\n```\r\n", None),
    ],
)
def test_open_fence(text: str, expected: str | None):
    assert open_fence(text) == expected


PROSE = "One line.\nAnother.\n\nNext.\n"
TABLE = "| a | b |\n| - | - |\n| 1 | 2 |\n\nAfter the table."
CODE = "Text.\n```py\none\n\ntwo\n```\n\nAfter."


@pytest.mark.parametrize(
    ("sent", "incoming", "soft_limit", "expected"),
    [
        # At the end of a blank line, once the message is long enough.
        ("", PROSE, 1, len("One line.\nAnother.\n\n")),
        ("", PROSE, 20, len("One line.\nAnother.\n\n")),
        ("", PROSE, 21, None),
        # What was sent already counts.
        ("One line.\n", "Another.\n\nNext.\n", 20, len("Another.\n\n")),
        ("One line.\nAnother.\n", "\nNext.\n", 20, len("\n")),
        ("One line.\nAnother.\n\n", "Next.\n", 20, 0),
        ("One line.\nAnother.\n\nNe", "xt.\n", 1, None),
        # A table is not cut in two.
        ("", TABLE, 1, len("| a | b |\n| - | - |\n| 1 | 2 |\n\n")),
        # A code block is, between two of its lines.
        ("", CODE, 1, len("Text.\n```py\n")),
        ("", CODE, 13, len("Text.\n```py\none\n")),
        ("", CODE, 17, len("Text.\n```py\none\n\n")),
        ("", CODE, 18, len("Text.\n```py\none\n\ntwo\n")),
        ("", CODE, 22, len("Text.\n```py\none\n\ntwo\n```\n\n")),
        ("```p", "y\ncode\n", 1, len("y\n")),
        # Another fence in it does not end it, and text can follow right after.
        ("", "```\n~~~\n```\nText.\n\n", 5, len("```\n~~~\n")),
        ("", "```\n~~~\n```\nText.\n\n", 9, len("```\n~~~\n```\nText.\n\n")),
        # Inline code opens no block to break in.
        ("", "```x``` is code\nmore\n\nNext.\n", 1, len("```x``` is code\nmore\n\n")),
        # A line of white space is blank to the eye.
        ("", "Text.\n  \t\nNext.", 1, len("Text.\n  \t\n")),
        ("", "Text.\r\nMore.\r\n\r\nNext.\r\n", 1, len("Text.\r\nMore.\r\n\r\n")),
        ("", "No break at all", 1, None),
        ("", "", 1, None),
    ],
)
def test_split_point(sent: str, incoming: str, soft_limit: int, expected: int | None):
    assert split_point(sent, incoming, soft_limit) == expected


@pytest.mark.parametrize(
    ("lines", "expected"),
    [
        ("\n", True),
        ("text\n\n", True),
        ("text\n \t\n", True),
        ("text\r\n\r\n", True),
        ("\n\n", True),
        ("a\n", False),
        ("text\na\n", False),
        ("\n .\n", False),
    ],
)
def test_ends_in_blank_line(lines: str, expected: bool):
    assert _ends_in_blank_line(lines) is expected
