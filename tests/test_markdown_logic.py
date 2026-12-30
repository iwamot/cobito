from __future__ import annotations

from itertools import product

from cobito._markdown_logic import (
    _ends_in_blank_line,
    note_after_reply,
    open_fence,
    split_point,
)


def test_a_note_is_a_paragraph_of_its_own_after_what_was_written():
    for before in ("", "A sentence stopped wh", "A line\n"):
        *_, last = (before + note_after_reply("The note.")).split("\n\n")
        assert last.strip("\n") == "The note."


# Lines a reply is made of: prose, blank lines, table rows, fences that open
# (with and without a language, indented, wider) and fences that only close,
# and lines that only look like fences.
LINES = [
    "text",
    "",
    "| a | b |",
    "```",
    "```python",
    "   ```",
    "````",
    "    ```",
    "``",
    "x ```",
    "```  ",
]


def reference_open_fence(lines: list[str]) -> str | None:
    """The fence state, line by line, the way a reader tracks it."""
    opener = None
    for line in lines:
        indent = len(line) - len(line.lstrip(" "))
        body = line.lstrip(" ")
        ticks = len(body) - len(body.lstrip("`"))
        if indent > 3 or ticks < 3:
            continue
        if opener is None:
            opener = body
        elif body.strip("` ") == "" and ticks >= len(opener) - len(opener.lstrip("`")):
            opener = None
    return opener


def test_open_fence_follows_every_document_of_up_to_four_lines():
    checked = 0
    for n in range(5):
        for lines in product(LINES, repeat=n):
            text = "".join(line + "\n" for line in lines)
            assert open_fence(text) == reference_open_fence(list(lines)), text
            # Lines may end as Windows has them.
            assert open_fence(text.replace("\n", "\r\n")) == open_fence(text), text
            # A last line still on its way does not count yet.
            for partial in LINES:
                assert open_fence(text + partial) == open_fence(text), (text, partial)
            checked += 1
    assert checked > 10_000


def test_a_code_block_opens_and_closes_as_commonmark_has_it():
    infos = ["", " ", "py", " py", "a`b", " `x` ```", "a~b", " ~~~"]
    trails = ["", " ", " \t", "py", " x", " ~", " `"]
    for char, width, indent, info in product("`~", range(2, 6), range(5), infos):
        opener = char * width + info
        opens = width >= 3 and indent <= 3 and not (char == "`" and "`" in info)
        opened = f"{' ' * indent}{opener}\nx\n"
        assert open_fence(opened) == (opener if opens else None), opened
        if not opens:
            continue
        for other, length, inset, trail in product("`~", range(2, 7), range(5), trails):
            closes = (
                other == char
                and length >= width
                and inset <= 3
                and not trail.strip(" \t")
            )
            text = f"{opened}{' ' * inset}{other * length}{trail}\n"
            assert open_fence(text) == (None if closes else opener), text


# Replies, `¶` standing wherever a message may end once it is long enough.
DOCUMENTS = [
    "One line.\nAnother.\n\n¶Next.\n",
    "| a | b |\n| - | - |\n| 1 | 2 |\n\n¶After the table.",
    "Text.\n```py\n¶one\n¶\n¶two\n¶```\n\n¶After.",
    "```\n¶~~~\n¶```\nText right after.\n\n¶",
    "Blank to the eye.\n  \t\n¶Next.",
    "Windows.\r\nLines.\r\n\r\n¶Next.\r\n",
    # Inline code opens no block to break in.
    "```x``` is code\nmore\n\n¶Next.\nrest\n",
    "No break at all",
]


def test_a_message_ends_at_the_first_place_it_may_once_it_is_long_enough():
    for document in DOCUMENTS:
        *parts, last = document.split("¶")
        text = "".join([*parts, last])
        places = [len("".join(parts[: n + 1])) for n in range(len(parts))]
        for sent, limit in product(range(len(text)), range(1, len(text) + 2)):
            ends = [place for place in places if place >= max(sent, limit)]
            assert split_point(text[:sent], text[sent:], limit) == (
                ends[0] - sent if ends else None
            ), (text, sent, limit)


def test_a_line_is_blank_when_nothing_shows_in_it():
    for before, (line, blank) in product(
        ("", "text\n", "\n"),
        (
            ("\n", True),
            (" \t\n", True),
            ("\r\n", True),
            ("a\n", False),
            (" .\n", False),
        ),
    ):
        assert _ends_in_blank_line(before + line) == blank, (before, line)
