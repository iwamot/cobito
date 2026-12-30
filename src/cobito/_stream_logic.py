"""Pure logic for streaming a reply: what to ask of Slack next, and what its answer changes.

A reply is written into a message until that is full, or Slack closes it, and
goes on in a new one. Where it has come to is a `StreamState`. `next_step` says
what to ask of Slack from there, and `after` where Slack's answer leads.
Asking for one step after the other until there is none left takes the reply
to its goal. However Slack answers, the steps come to an end: a close that
fails is tried again `MAX_CLOSES` times in all, and anything else once.

`finishing`, `given_up` and `stopped` say what a reply is to end with: all of
it, or a note that says why not. `cobito._stream_service` does the asking.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, replace
from enum import Enum, auto
from typing import Never

from cobito._errors_logic import error_reason, may_have_gone_through
from cobito._fields_logic import NoTimestampError, text_in
from cobito._markdown_logic import (
    SOFT_MESSAGE_LENGTH,
    note_after_reply,
    open_fence,
    split_point,
)
from cobito._texts import SHUTDOWN_TEXT

# How often closing one message is tried before giving it up.
MAX_CLOSES = 3

# What Slack is given to show: Markdown, or a change to a task.
Chunks = tuple[dict, ...]


class Outcome(Enum):
    """What came of a call to Slack."""

    TAKEN = auto()
    # The message takes no more text.
    FULL = auto()
    # The message is not streaming any more: an earlier close went through, or
    # Slack closed it itself, as it does some 10 minutes after it opened.
    CLOSED = auto()
    REFUSED = auto()
    # No answer came, so it may have gone through or not; or one that does not
    # say which message it made.
    UNANSWERED = auto()


def read_outcome(error: Exception) -> Outcome:
    """
    Read what came of a call to Slack that raised.

    Args:
        error (Exception): What the call raised.

    Returns:
        Outcome: What came of it; never `TAKEN`.
    """
    if isinstance(error, NoTimestampError) or may_have_gone_through(error):
        return Outcome.UNANSWERED
    reason = error_reason(error)
    if reason == "msg_too_long":
        return Outcome.FULL
    if reason == "message_not_in_streaming_state":
        return Outcome.CLOSED
    return Outcome.REFUSED


class Doubt(Enum):
    """What a close that got no answer may have done."""

    NONE = auto()
    # The message may be closed already.
    CLOSED = auto()
    # So it may, with the last of the reply in it.
    WHOLE = auto()


@dataclass(frozen=True)
class Message:
    """The message a reply is being written into."""

    ts: str
    # The Markdown in it.
    text: str = ""
    # It takes nothing more, and is to be closed as it is.
    is_full: bool = False
    # How often closing it has failed.
    closes: int = 0
    doubt: Doubt = Doubt.NONE


@dataclass(frozen=True)
class Start:
    """Open a new message with chunks, leaving the rest for later."""

    chunks: Chunks
    rest: Chunks


@dataclass(frozen=True)
class Add:
    """Add chunks to the open message."""

    message: Message
    chunks: Chunks


@dataclass(frozen=True)
class Close:
    """Close the open message with chunks, leaving the rest for the next one."""

    message: Message
    chunks: Chunks
    rest: Chunks
    metadata: dict | None


@dataclass(frozen=True)
class Find:
    """Look in the thread for a message whose opening got no answer."""


@dataclass(frozen=True)
class Post:
    """Post the note as a message of its own."""

    text: str


Step = Start | Add | Close | Find | Post


@dataclass(frozen=True)
class Writing:
    """The reply is to get more."""


@dataclass(frozen=True)
class Finishing:
    """The reply has all it is to have, and its last message is to be closed."""

    # What the last message is to keep.
    metadata: dict | None = None


@dataclass(frozen=True)
class Telling:
    """The reply was given up, and the thread is to be told so."""

    note: str


@dataclass(frozen=True)
class Told:
    """The reply was given up, and nothing is left to tell."""


Goal = Writing | Finishing | Telling | Told


@dataclass(frozen=True)
class StreamState:
    """Where a streamed reply has come to."""

    goal: Goal = Writing()
    # What Slack is not known to have yet, oldest first.
    held: Chunks = ()
    # The message that is open, if one is.
    message: Message | None = None
    # What the next message opens with: a code block that goes on.
    opening: str = ""
    # A message may be open that nobody was told the timestamp of.
    is_lost: bool = False
    # The last step failed, and nothing goes on until the app says how.
    failed: bool = False


def with_more(
    state: StreamState, *, markdown_text: str | None, chunks: list[dict] | None
) -> StreamState:
    """
    Give a reply more to show.

    A message that may be closed already is only closed for sure, and what is
    held goes in the next one: closing it with that could not tell whether it
    got there.

    Args:
        state (StreamState): Where the reply has come to.
        markdown_text (str | None): Markdown to show.
        chunks (list[dict] | None): Task updates to show after it.

    Returns:
        StreamState: Where it is with that held.
    """
    more = (*_markdown(markdown_text or ""), *(chunks or ()))
    if not more:
        return state
    return replace(
        state,
        goal=Writing(),
        held=_joined(state.held, more),
        message=_not_in_doubt(state.message),
        failed=False,
    )


def finishing(
    state: StreamState,
    *,
    markdown_text: str | None,
    chunks: list[dict] | None,
    metadata: dict | None,
) -> StreamState:
    """
    Have a reply finished, with what it ends with if anything.

    Args:
        state (StreamState): Where the reply has come to.
        markdown_text (str | None): Markdown it ends with.
        chunks (list[dict] | None): Task updates it ends with.
        metadata (dict | None): What its last message is to keep.

    Returns:
        StreamState: Where it is, to be finished.
    """
    return replace(
        with_more(state, markdown_text=markdown_text, chunks=chunks),
        goal=Finishing(metadata),
        failed=False,
    )


def given_up(state: StreamState, note: str) -> StreamState:
    """
    Give a reply up, to tell the thread so.

    A message that may be closed already is only closed for sure, and the note
    is posted: closing it with the note could not tell whether it got there.

    Args:
        state (StreamState): Where the reply has come to.
        note (str): What to tell.

    Returns:
        StreamState: Where it is, to be ended with the note.
    """
    return replace(
        state,
        goal=Telling(note),
        message=_only_to_be_closed(state.message),
        failed=False,
    )


def stopped(state: StreamState) -> StreamState:
    """
    Say how a reply ends when the app stops.

    Args:
        state (StreamState): Where the reply has come to.

    Returns:
        StreamState: Where it is, to be ended with `SHUTDOWN_TEXT` when there
            was more to come, or what there was may be missing. A reply that
            has all it is to have only goes on to its end, and so does one that
            was given up, with the note it has.
    """
    match state.goal:
        case Writing():
            return given_up(state, SHUTDOWN_TEXT)
        case Finishing() if state.is_lost:
            return given_up(state, SHUTDOWN_TEXT)
    return replace(state, failed=False)


def _only_to_be_closed(message: Message | None) -> Message | None:
    """Have a message closed as it is when it may be closed already."""
    if message is None or message.doubt is Doubt.NONE:
        return message
    return replace(message, is_full=True)


def _not_in_doubt(message: Message | None) -> Message | None:
    """Have a message closed first when it may be, the reply not being whole."""
    if message is None or message.doubt is Doubt.NONE:
        return message
    return replace(message, is_full=True, doubt=Doubt.CLOSED)


def next_step(state: StreamState, buffer_size: int) -> Step | None:
    """
    Say what to ask of Slack next.

    Args:
        state (StreamState): Where the reply has come to.
        buffer_size (int): How much Markdown to gather before it is sent.

    Returns:
        Step | None: The step, or None when there is nothing to do for now.
    """
    if state.failed:
        return None
    if state.message is not None and state.message.is_full:
        return Close(state.message, (), state.held, None)
    match state.goal:
        case Writing():
            return _step_to_write(state, buffer_size)
        case Finishing(metadata):
            return _step_to_finish(state, metadata)
        case Telling(note):
            return _step_to_tell(state, note)
        case Told():
            return None
        case unknown:
            return _step_to_nowhere(unknown)


def _step_to_nowhere(goal: Never) -> None:
    """
    No step, for a goal that is none of those there are.

    Taking `Never` has the type checker say when a goal is left out above.
    """
    return


def _step_to_write(state: StreamState, buffer_size: int) -> Step | None:
    """The next step of a reply that is to get more."""
    now, rest = _until_break(state)
    if rest:
        return _step_past_break(state, now, rest)
    if not _is_due(state.held, buffer_size):
        return None
    if state.message is None:
        return _start(state, state.held, ())
    return Add(state.message, state.held)


def _step_to_finish(state: StreamState, metadata: dict | None) -> Step | None:
    """The next step of a reply that has all it is to have."""
    now, rest = _until_break(state)
    if rest:
        return _step_past_break(state, now, rest)
    if state.message is not None:
        return Close(state.message, state.held, (), metadata)
    return _start(state, state.held, ()) if state.held else None


def _step_to_tell(state: StreamState, note: str) -> Step:
    """The next step of a reply that was given up."""
    if state.message is not None:
        told = _markdown(note_after_reply(note))
        return Close(state.message, _joined(state.held, told), (), None)
    return Find() if state.is_lost else Post(note)


def _step_past_break(state: StreamState, now: Chunks, rest: Chunks) -> Step:
    """End the message at a break, the rest going in the next one."""
    if state.message is None:
        return _start(state, now, rest)
    return Close(state.message, now, rest, None)


def after(
    state: StreamState, step: Step, outcome: Outcome, *, ts: str | None = None
) -> StreamState:
    """
    Say where a step leads.

    Args:
        state (StreamState): Where the reply was before the step.
        step (Step): The step.
        outcome (Outcome): What came of it.
        ts (str | None): The message that was opened or found.

    Returns:
        StreamState: Where the reply is after it.
    """
    match step:
        case Start():
            return _after_start(state, step, outcome, ts)
        case Add():
            return _after_add(state, step, outcome)
        case Close():
            return _after_close(state, step, outcome)
        case Find():
            found = None if ts is None else Message(ts)
            return replace(state, is_lost=False, message=found)
        case Post():
            # The note is the last that can be done.
            return replace(state, goal=Told(), failed=outcome is not Outcome.TAKEN)
        case unknown:
            return _after_unknown(state, unknown)


def _after_unknown(state: StreamState, unknown: Never) -> StreamState:
    """
    Fail the reply on a step or an outcome that is none of those there are.

    Whether anything was shown cannot be told, so what was held is not sent
    again. Taking `Never` has the type checker say when one is left out.
    """
    return _failed(state, ())


def _after_start(
    state: StreamState, step: Start, outcome: Outcome, ts: str | None
) -> StreamState:
    if outcome is Outcome.TAKEN and ts is not None:
        opened = Message(ts, text=_text_of(step.chunks))
        return replace(state, message=opened, opening="", held=step.rest)
    if outcome is Outcome.UNANSWERED:
        return replace(_failed(state, step.rest), is_lost=True)
    return _failed(state, state.held)


def _after_add(state: StreamState, step: Add, outcome: Outcome) -> StreamState:
    message = step.message
    match outcome:
        case Outcome.TAKEN:
            text = message.text + _text_of(step.chunks)
            return replace(state, message=replace(message, text=text), held=())
        case Outcome.FULL:
            return replace(state, message=replace(message, is_full=True))
        case Outcome.CLOSED:
            return _moved_on(state, message.text)
        case Outcome.REFUSED:
            return _failed(state, state.held)
        case Outcome.UNANSWERED:
            # It may be there already, so it is not sent again.
            return _failed(state, ())
        case unknown:
            return _after_unknown(state, unknown)


def _after_close(state: StreamState, step: Close, outcome: Outcome) -> StreamState:
    message = step.message
    match outcome:
        case Outcome.TAKEN:
            return _closed_with(state, step)
        case Outcome.CLOSED if message.doubt is Doubt.NONE:
            # It was closed before, without what it was to end with.
            return _moved_on(state, message.text)
        case Outcome.CLOSED if message.is_full and message.doubt is Doubt.WHOLE:
            # The reply is whole after all, so there is nothing to tell.
            return replace(_moved_on(state, message.text), goal=Told())
        case Outcome.CLOSED:
            return _closed_with(state, step)
        case Outcome.FULL if not message.is_full:
            # Only an open message can be too long, so no close went through.
            full = replace(message, is_full=True, doubt=Doubt.NONE)
            return replace(state, message=full)
    return _after_failed_close(state, step, outcome)


def _closed_with(state: StreamState, step: Close) -> StreamState:
    """Where the reply is when its message closed with what it was to end with."""
    message = step.message
    closed = _moved_on(state, message.text + _text_of(step.chunks))
    # A full message is closed without the note.
    told = isinstance(state.goal, Telling) and not message.is_full
    return replace(closed, held=step.rest, goal=Told() if told else state.goal)


def _after_failed_close(
    state: StreamState, step: Close, outcome: Outcome
) -> StreamState:
    """Where the reply is when its message could not be closed."""
    message = step.message
    tried = replace(
        message,
        closes=message.closes + 1,
        doubt=_doubt_after(state, step, outcome),
    )
    if tried.closes < MAX_CLOSES:
        return replace(state, message=tried)
    if isinstance(state.goal, Telling):
        # The note goes in a post.
        return _moved_on(state, tried.text)
    if tried.doubt is Doubt.NONE:
        return _failed(replace(state, message=replace(tried, closes=0)), state.held)
    # What the message was to end with may be there, so only the rest is held.
    is_full = tried.is_full or bool(step.rest)
    return _failed(
        replace(state, message=replace(tried, closes=0, is_full=is_full)), step.rest
    )


def _doubt_after(state: StreamState, step: Close, outcome: Outcome) -> Doubt:
    """
    What is in doubt of a message after a close of it failed.

    The reply may be whole only while every close that got no answer had the
    last of it.
    """
    message = step.message
    if outcome is not Outcome.UNANSWERED:
        return message.doubt
    ends = isinstance(state.goal, Finishing) and not (step.rest or message.is_full)
    return Doubt.WHOLE if ends and message.doubt is not Doubt.CLOSED else Doubt.CLOSED


def _failed(state: StreamState, held: Chunks) -> StreamState:
    """
    Stop at a step that failed.

    A task update that Slack refused is not held any longer, since it would
    have the note refused too.
    """
    return replace(state, failed=True, held=_markdown(_text_of(held)))


def _moved_on(state: StreamState, text: str) -> StreamState:
    """
    Leave the message, which holds this text, for a new one to follow.

    Slack closes the code block a message ends inside, so the next one opens
    it again.
    """
    fence = open_fence(text)
    opening = "" if fence is None else f"{fence}\n"
    return replace(state, message=None, opening=opening)


def _start(state: StreamState, chunks: Chunks, rest: Chunks) -> Start:
    return Start(_joined(_markdown(state.opening), chunks), rest)


def _until_break(state: StreamState) -> tuple[Chunks, Chunks]:
    """
    Part what is held at the break where the message ends, if there is one.

    Nothing is left for the next message when it does not end yet, also when
    the break comes last: no new message is needed until there is more.
    """
    text = _markdown_in(state.held[0]) if state.held else None
    if text is None:
        return state.held, ()
    sent = state.opening if state.message is None else state.message.text
    at = split_point(sent, text, SOFT_MESSAGE_LENGTH)
    if at is None:
        return state.held, ()
    return _markdown(text[:at]), (*_markdown(text[at:]), *state.held[1:])


def _is_due(held: Chunks, buffer_size: int) -> bool:
    """Whether what is held is sent now: a task update is, and enough Markdown."""
    return bool(held) and (
        len(_text_of(held)) >= buffer_size
        or any(_markdown_in(chunk) is None for chunk in held)
    )


def _markdown(text: str) -> Chunks:
    """Markdown as chunks; none for no text."""
    return ({"type": "markdown_text", "text": text},) if text else ()


def _markdown_in(chunk: dict) -> str | None:
    """
    The Markdown a chunk carries, or None for a chunk of any other kind.

    One that holds no text to read is of another kind too: it goes to Slack as
    it is, and Slack answers for it.
    """
    return text_in(chunk, "text") if chunk.get("type") == "markdown_text" else None


def _text_of(chunks: Chunks) -> str:
    """The Markdown that chunks carry."""
    return "".join(_markdown_in(chunk) or "" for chunk in chunks)


def _joined(chunks: Chunks, more: Chunks) -> Chunks:
    """Chunks with more after them, Markdown that meets being made one."""
    last = _markdown_in(chunks[-1]) if chunks else None
    first = _markdown_in(more[0]) if more else None
    if last is None or first is None:
        return (*chunks, *more)
    return (*chunks[:-1], *_markdown(last + first), *more[1:])


def unheld_streaming_message(
    messages: list[dict], states: Iterable[StreamState]
) -> str | None:
    """
    Find the newest message of a thread still streaming that no reply is written into.

    Args:
        messages (list[dict]): The thread's messages, oldest first.
        states (Iterable[StreamState]): Where every reply has come to.

    Returns:
        str | None: The message's timestamp, or None when there is none.
    """
    held = {state.message.ts for state in states if state.message is not None}
    for message in reversed(messages):
        ts = text_in(message, "ts")
        is_streaming = message.get("streaming_state") == "in_progress"
        if is_streaming and ts is not None and ts not in held:
            return ts
    return None
