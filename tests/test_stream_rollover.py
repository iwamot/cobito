from __future__ import annotations

from itertools import product

from cobito._stream_logic import open_fence, split_point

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


def test_a_line_of_inline_code_does_not_make_the_reply_reopen_a_block():
    for code in ("```x``` is code", "```` a ``` b ````", "``` ```"):
        sent = f"{code}\n"
        # Outside a block, the message ends at a blank line and not before.
        assert split_point(sent, "more\n\nrest", 1) == (len("more\n\n"), None)


def reference_split_point(sent: str, incoming: str, limit: int):
    """The first end, by trying every one, that is long enough and ends a
    blank line outside a code block or any line inside one."""
    text = sent + incoming
    for k in range(len(incoming) + 1):
        end = len(sent) + k
        head = text[:end]
        if len(head) < limit or not head.endswith("\n"):
            continue
        fence = open_fence(head)
        if fence is not None or head.endswith("\n\n"):
            return k, fence
    return None


def test_split_point_is_the_first_safe_break_past_the_limit():
    pieces = ["a", "\n", "\n\n", "```\n", "```py\n", "| r |\n", "b\n\nc"]
    checked = 0
    for sent_parts in product(pieces, repeat=3):
        sent = "".join(sent_parts)
        for incoming_parts in product(pieces, repeat=2):
            incoming = "".join(incoming_parts)
            for limit in [0, 1, 3, len(sent), len(sent) + 2, len(sent + incoming) + 1]:
                saved = (sent, incoming)
                got = split_point(sent, incoming, limit)
                assert got == reference_split_point(sent, incoming, limit), (
                    sent,
                    incoming,
                    limit,
                )
                assert (sent, incoming) == saved
                checked += 1
    assert checked > 10_000
