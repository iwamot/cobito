"""Pure logic for the streaming reply: its state, its breaks, and its notes.

The SDK helper buffers markdown until its buffer size and only then calls
the API, so an append that raised — and the buffered appends before it —
never reached Slack. That tail is kept as `PendingAppend`s until a call
reports having reached the API, and a rollover replays it into the fresh
message with nothing lost.

Where a reply has come to is a `StreamState`, and what a call to Slack did to
it is a function from one state to the next. The stream I/O itself lives in
`cobito._stream_service`.
"""

from __future__ import annotations

import re
from collections.abc import Container
from dataclasses import dataclass, replace
from enum import Enum, auto

from slack_sdk.errors import SlackApiError
from slack_sdk.web.async_slack_response import AsyncSlackResponse


def is_message_too_long(error: SlackApiError) -> bool:
    """
    Tell whether a stream call failed because the message is full.

    Args:
        error (SlackApiError): The error the chat stream call raised.

    Returns:
        bool: True if Slack answered `msg_too_long`; False for any other
            failure, including one that never carried a response.
    """
    return _reason(error) == "msg_too_long"


def is_no_longer_streaming(error: SlackApiError) -> bool:
    """
    Tell whether a stream call failed because the message is closed already.

    Args:
        error (SlackApiError): The error the chat stream call raised.

    Returns:
        bool: True if Slack answered `message_not_in_streaming_state`; False
            for any other failure, including one that never carried a
            response.
    """
    return _reason(error) == "message_not_in_streaming_state"


def _reason(error: SlackApiError) -> object:
    if not isinstance(error.response, AsyncSlackResponse):
        return None
    return error.response.get("error")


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


@dataclass(frozen=True)
class PendingAppend:
    """One append handed to the current stream but possibly not delivered."""

    markdown_text: str | None
    chunks: list[dict] | None


class Message(Enum):
    """What is known of the message the reply is being written to."""

    NOT_OPENED = auto()
    # The call that opens it got no answer, so it may be open, with a
    # timestamp nobody was told.
    MAYBE_OPENED = auto()
    OPENED = auto()
    # It may be closed without what the reply ends with: a close got no
    # answer, or Slack said it was no longer streaming, having closed it
    # itself.
    MAYBE_CLOSED = auto()


class End(Enum):
    """Where the last append of the reply, such as a note, has got to."""

    # Handed to the current message: Slack has it, or it is still pending.
    HANDED = auto()
    # Lost on the way to a new message, which failed before its turn came.
    NOT_HANDED = auto()
    # In a close that got no answer, so Slack saying later that the message is
    # no longer streaming can mean that the close went through.
    IN_UNANSWERED_CLOSE = auto()
    # In the call that opened the message and got no answer, so the message
    # has it if there is one.
    IN_UNANSWERED_START = auto()


class Call(Enum):
    """What a call to Slack does, and what goes with it."""

    # Appends, opening the message if need be, with all that is pending.
    APPEND = auto()
    # Closes the message with all that is pending. One not opened yet is opened
    # by a call of its own first, which carries nothing.
    CLOSE = auto()
    # Closes the message as it stands.
    BARE_CLOSE = auto()


@dataclass(frozen=True)
class StreamState:
    """Where a streamed reply has come to."""

    message: Message = Message.NOT_OPENED
    # The markdown handed to the current message, delivered or not.
    text: str = ""
    # The appends handed to the current message that no call has confirmed
    # reached Slack, oldest first: what a rollover replays.
    pending: tuple[PendingAppend, ...] = ()
    end: End = End.HANDED
    # The reply was given up, and nothing is to be added to it.
    abandoned: bool = False


def handed(state: StreamState, append: PendingAppend, *, last: bool) -> StreamState:
    """
    Take an append as handed to the current message.

    Args:
        state (StreamState): The state before.
        append (PendingAppend): The append.
        last (bool): Whether the reply ends with it: it is given with the
            close, or is the last to be replayed into a new message.

    Returns:
        StreamState: The state with the append pending.
    """
    return replace(
        state,
        text=state.text + (append.markdown_text or ""),
        pending=(*state.pending, append),
        end=End.HANDED if last else state.end,
    )


def closing(
    state: StreamState, append: PendingAppend, *, started: bool
) -> StreamState | None:
    """
    Take the reply as about to be closed, with what it ends with if anything.

    A close with nothing to add leaves the state as it is, so that when a close
    is tried again, what the reply ends with stays the last to replay.

    Args:
        state (StreamState): The state before.
        append (PendingAppend): What the close was given to end the reply with.
        started (bool): Whether the reply has a stream to close.

    Returns:
        StreamState | None: The state to close in, or None when there is
            nothing to close: the reply was given up, or it never started and
            is given nothing to end with.
    """
    if state.abandoned:
        return None
    if not append.markdown_text and not append.chunks:
        return state if started else None
    return handed(state, append, last=True)


def landed(state: StreamState) -> StreamState:
    """
    Take all that was pending as having reached Slack.

    Args:
        state (StreamState): The state before.

    Returns:
        StreamState: The state with nothing pending and the message opened.
    """
    return replace(state, message=_known(state.message, opened=True), pending=())


def goes_on_in_a_new_message(state: StreamState, error: SlackApiError) -> bool:
    """
    Tell whether what Slack refused is to be sent in a new message.

    It is when the message is full, and when Slack has closed the message
    itself, as it does some 10 minutes after it opened. Where a close got no
    answer before, the message being closed can mean that the close went
    through, with what it carried, so that is not sent again.

    Args:
        state (StreamState): The state before the call that failed.
        error (SlackApiError): The error the call raised.

    Returns:
        bool: True when the reply goes on in a new message.
    """
    return is_message_too_long(error) or (
        is_no_longer_streaming(error) and state.message is not Message.MAYBE_CLOSED
    )


def unanswered(state: StreamState, call: Call, *, opened: bool) -> StreamState:
    """
    Take a call as having got no answer: it may have gone through or not.

    Args:
        state (StreamState): The state before.
        call (Call): What the call does.
        opened (bool): Whether the message has a timestamp. Without one, the
            call that got no answer is the one that opens the message.

    Returns:
        StreamState: The state with what may have happened.
    """
    if not opened:
        in_start = call is Call.APPEND and state.end is End.HANDED
        return replace(
            state,
            message=Message.MAYBE_OPENED,
            end=End.IN_UNANSWERED_START if in_start else state.end,
        )
    if call is Call.APPEND:
        return replace(state, message=_known(state.message, opened=True))
    in_close = call is Call.CLOSE and state.end is End.HANDED
    return replace(
        state,
        message=Message.MAYBE_CLOSED,
        end=End.IN_UNANSWERED_CLOSE if in_close else state.end,
    )


def refused(
    state: StreamState, *, opened: bool, no_longer_streaming: bool
) -> StreamState:
    """
    Take a call as refused by Slack, having changed nothing.

    Args:
        state (StreamState): The state before.
        opened (bool): Whether the message has a timestamp.
        no_longer_streaming (bool): Whether Slack said that the message is
            closed already.

    Returns:
        StreamState: The state with what the refusal tells of the message.
    """
    if no_longer_streaming:
        return replace(state, message=Message.MAYBE_CLOSED)
    return replace(state, message=_known(state.message, opened=opened))


def moved_on(
    state: StreamState,
) -> tuple[StreamState, tuple[PendingAppend, ...], str | None]:
    """
    Leave the current message for a new one.

    Slack closes the code block a finalized message ends inside, so the one
    that what was delivered ends in is opened again in the new message.

    Args:
        state (StreamState): The state before.

    Returns:
        tuple[StreamState, tuple[PendingAppend, ...], str | None]: The state
            of the new message with nothing handed to it, the appends to
            replay into it, and the fence line to open it with, or None.
    """
    undelivered = sum(len(item.markdown_text or "") for item in state.pending)
    return (
        replace(
            state,
            # One that may be open with no timestamp may be so still.
            message=Message.MAYBE_OPENED
            if state.message is Message.MAYBE_OPENED
            else Message.NOT_OPENED,
            text="",
            pending=(),
            end=End.NOT_HANDED if state.pending else End.HANDED,
        ),
        state.pending,
        open_fence(state.text[: len(state.text) - undelivered]),
    )


class Unfound(Enum):
    """A message that may be open with a timestamp nobody was told."""

    WITH_NOTE = auto()
    WITHOUT_NOTE = auto()


def note_was_dropped(state: StreamState) -> bool:
    """
    Tell whether closing again has to give the note again.

    Args:
        state (StreamState): The state after a close with the note failed.

    Returns:
        bool: True when moving on to a new message failed before the note was
            handed to it; False when the stream still holds the note.
    """
    return state.end is End.NOT_HANDED


def note_is_left(before: StreamState, after: StreamState, *, closed: bool) -> bool:
    """
    Tell whether the message is sure to have been closed with the note.

    Slack saying that the message is no longer streaming, after a close with
    the note got no answer, means that the close went through, unless the
    message may have been closed without the note before.

    Args:
        before (StreamState): The state before the closes with the note.
        after (StreamState): The state after them.
        closed (bool): True when one of them closed the message, False when
            Slack said that it was closed already.

    Returns:
        bool: True when the note is there.
    """
    return closed or (
        after.end is End.IN_UNANSWERED_CLOSE
        and before.message is not Message.MAYBE_CLOSED
    )


def unfound_message(state: StreamState, *, note_given: bool) -> Unfound | None:
    """
    Tell whether to look in the thread for a message opened with no answer.

    Args:
        state (StreamState): The state the reply failed in.
        note_given (bool): Whether the stream was given the note.

    Returns:
        Unfound | None: Whether that message was opened with the note, or None
            when there is none to look for.
    """
    if state.message is not Message.MAYBE_OPENED:
        return None
    if note_given and state.end is End.IN_UNANSWERED_START:
        return Unfound.WITH_NOTE
    return Unfound.WITHOUT_NOTE


def _known(message: Message, *, opened: bool) -> Message:
    """What is known of the message, given whether it has a timestamp."""
    if opened and message in (Message.NOT_OPENED, Message.MAYBE_OPENED):
        return Message.OPENED
    return message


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
    of only the same character, at least as many as it opened with.

    Args:
        text (str): Markdown streamed so far.

    Returns:
        str | None: The line that opened the block, as written after its
            indentation, or None outside one.
    """
    opener: str | None = None
    opened_with = ""
    for line in text.split("\n")[:-1]:
        match = _FENCE.fullmatch(line)
        if match is None:
            continue
        fence, rest = match.groups()
        if opener is None:
            opener, opened_with = fence + rest, fence
        elif fence.startswith(opened_with) and not rest.strip(" \t"):
            opener = None
    return opener


def split_point(
    sent: str, incoming: str, soft_limit: int
) -> tuple[int, str | None] | None:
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
        tuple[int, str | None] | None: How much of incoming belongs to the
            current message, the rest opening the next one, and the fence
            line the next message opens with when the break falls inside a
            code block; None when the message does not end within incoming.
    """
    text = sent + incoming
    start = len(sent)
    for end in range(max(start, soft_limit, 1), len(text) + 1):
        if text[end - 1] != "\n":
            continue
        fence = open_fence(text[:end])
        if fence is not None or text[end - 2 : end] == "\n\n":
            return end - start, fence
    return None


def unheld_streaming_message(
    messages: list[dict], held: Container[str | None]
) -> str | None:
    """
    Find the newest message of a thread still streaming that no stream holds.

    Args:
        messages (list[dict]): The thread's messages, oldest first.
        held (Container[str | None]): The timestamps of the messages open streams
            are writing.

    Returns:
        str | None: The message's timestamp, or None when there is none.
    """
    for message in reversed(messages):
        ts = message.get("ts")
        if (
            message.get("streaming_state") == "in_progress"
            and isinstance(ts, str)
            and ts not in held
        ):
            return ts
    return None
