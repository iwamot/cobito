"""Pure logic for the Markdown of a streamed reply: where it breaks, and how a note follows it."""

from __future__ import annotations

import re


def note_after_reply(text: str) -> str:
    """
    Set a note off from the reply it is appended to.

    An app's own notes — a failure, a shutdown — are appended to whatever
    the reply had streamed so far, which is a sentence stopped wherever it
    was. Without a break the note reads as the next few words of it.

    Args:
        text (str): The note.

    Returns:
        str: The note, opening on a line of its own.
    """
    return f"\n\n{text}"


# How long a streamed message may grow before the reply moves on to the next
# one at its next paragraph break. Slack refuses a streamed message past about
# 12,000 characters (measured 2026-11-27, English and Japanese alike, so the
# limit counts characters rather than bytes). The margin is what a paragraph
# already under way when the mark is passed has left to finish in.
SOFT_MESSAGE_LENGTH = 10_000

# A code fence as CommonMark has it, and what follows it on its line. A line
# with more backticks after the first ones is inline code.
_FENCE = re.compile(r" {0,3}(`{3,}(?!.*`)|~{3,})(.*)")


def open_fence(text: str) -> str | None:
    """
    Tell whether text ends inside a fenced code block.

    Only whole lines count: a last line without its line break may still be
    on its way. A block opens on a line that starts with three or more
    backticks or tildes, indented by up to three spaces, and closes on a line
    of only the same character, at least as many as it opened with. A block
    indented further, inside a list, is not told from text.

    Args:
        text (str): Markdown streamed so far.

    Returns:
        str | None: The line that opened the block, as written after its
            indentation, or None outside one.
    """
    opener: str | None = None
    opened_with = ""
    for line in text.split("\n")[:-1]:
        match = _FENCE.fullmatch(line.removesuffix("\r"))
        if match is None:
            continue
        fence, rest = match.groups()
        if opener is None:
            opener, opened_with = fence + rest, fence
        elif fence.startswith(opened_with) and not rest.strip(" \t"):
            opener = None
    return opener


def split_point(sent: str, incoming: str, soft_limit: int) -> int | None:
    """
    Find where the current message should end within incoming.

    Once the message holds at least soft_limit characters it ends at the
    first break that keeps the reply's blocks whole: the end of a blank line
    outside a code block, or the end of any line inside one. A table ends at
    a blank line, so no table is cut in two. A code block can run past any
    paragraph, so it is cut between two of its lines: Slack closes the block
    the finished message ends inside, and the next message opens it again.

    Args:
        sent (str): Markdown already handed to the current message.
        incoming (str): Markdown about to be appended.
        soft_limit (int): The length past which the message may end.

    Returns:
        int | None: How much of incoming belongs to the current message, the
            rest opening the next one; None when the message does not end
            within incoming.
    """
    text = sent + incoming
    start = len(sent)
    for end in range(max(start, soft_limit, 1), len(text) + 1):
        if text[end - 1] != "\n":
            continue
        if _ends_in_blank_line(text[:end]) or open_fence(text[:end]) is not None:
            return end - start
    return None


def _ends_in_blank_line(lines: str) -> bool:
    """Whether the last of some whole lines holds nothing but white space."""
    return not lines[lines.rfind("\n", 0, -1) + 1 :].strip()
