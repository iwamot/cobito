from __future__ import annotations

from dataclasses import replace
from typing import Never, cast

import aiohttp
import pytest
from slack_sdk.errors import SlackApiError, SlackRequestError
from test_errors_logic import _error

from cobito._fields_logic import NoTimestampError
from cobito._stream_logic import (
    Add,
    Chunks,
    Close,
    Doubt,
    Find,
    Finishing,
    Message,
    Outcome,
    Post,
    Start,
    Step,
    StreamState,
    Telling,
    Told,
    Writing,
    _after_add,
    _after_close,
    _after_failed_close,
    _after_start,
    _after_unknown,
    _closed_with,
    _doubt_after,
    _failed,
    _is_due,
    _joined,
    _markdown,
    _markdown_in,
    _moved_on,
    _not_in_doubt,
    _only_to_be_closed,
    _start,
    _step_past_break,
    _step_to_finish,
    _step_to_nowhere,
    _step_to_tell,
    _step_to_write,
    _text_of,
    _until_break,
    after,
    finishing,
    given_up,
    next_step,
    read_outcome,
    stopped,
    unheld_streaming_message,
    with_more,
)
from cobito._texts import SHUTDOWN_TEXT


def _md(text: object) -> dict:
    return {"type": "markdown_text", "text": text}


TASK = {"type": "task_update", "id": "t1", "title": "Search", "status": "complete"}
METADATA = {"event_type": "cut", "event_payload": {}}
FINISHING = Finishing(METADATA)
TELLING = Telling("It failed.")
NOTE = (_md("\n\nIt failed."),)
HELLO = (_md("Hello"),)
REST = (_md("Rest"),)
HELLO_REST = (_md("HelloRest"),)

OPEN = Message("1.0", "Before. ")
FULL = replace(OPEN, is_full=True)
# An earlier close of it got no answer, so it may be closed already.
MAYBE_CLOSED = replace(OPEN, closes=1, doubt=Doubt.CLOSED)
MAYBE_WHOLE = replace(OPEN, closes=1, doubt=Doubt.WHOLE)
MAYBE_CLOSED_FULL = replace(MAYBE_CLOSED, is_full=True)
MAYBE_WHOLE_FULL = replace(MAYBE_WHOLE, is_full=True)

# As long as a message gets before it ends at a break.
PARAGRAPH = "word " * 2000 + "\n\n"
CODE = "```py\n" + "code\n" * 2000


# --- what the app does to a reply ----------------------------------------------


@pytest.mark.parametrize(
    ("state", "markdown_text", "chunks", "expected"),
    [
        (StreamState(), "Hello", None, StreamState(held=HELLO)),
        (StreamState(), None, [TASK], StreamState(held=(TASK,))),
        (StreamState(), "Hello", [TASK], StreamState(held=(*HELLO, TASK))),
        # It goes after what is held, as one text where Markdown meets.
        (StreamState(held=HELLO), "Rest", None, StreamState(held=HELLO_REST)),
        (
            StreamState(held=(*HELLO, TASK)),
            "Rest",
            [TASK],
            StreamState(held=(*HELLO, TASK, *REST, TASK)),
        ),
        # A reply that was to end, or stopped at a failure, goes on.
        (
            StreamState(FINISHING, failed=True),
            "Hello",
            None,
            StreamState(Writing(), HELLO),
        ),
        (StreamState(TELLING), "Hello", None, StreamState(Writing(), HELLO)),
        (StreamState(Told()), "Hello", None, StreamState(Writing(), HELLO)),
        # Where it had come to stays.
        (
            StreamState(opening="```\n", is_lost=True),
            "Hello",
            None,
            StreamState(held=HELLO, opening="```\n", is_lost=True),
        ),
        (
            StreamState(message=OPEN),
            "Hello",
            None,
            StreamState(held=HELLO, message=OPEN),
        ),
        # A message that may be closed already is closed first, the rest going on
        # after it.
        (
            StreamState(message=MAYBE_CLOSED),
            "Hello",
            None,
            StreamState(held=HELLO, message=MAYBE_CLOSED_FULL),
        ),
        (
            StreamState(FINISHING, message=MAYBE_WHOLE),
            "Hello",
            None,
            StreamState(Writing(), HELLO, MAYBE_CLOSED_FULL),
        ),
        # Nothing more changes nothing.
        (
            StreamState(FINISHING, HELLO, MAYBE_WHOLE, failed=True),
            None,
            None,
            StreamState(FINISHING, HELLO, MAYBE_WHOLE, failed=True),
        ),
        (StreamState(TELLING, HELLO), "", [], StreamState(TELLING, HELLO)),
        # An odd chunk is held as it came.
        (
            StreamState(held=HELLO),
            None,
            [{}, _md(None), {"text": "a"}],
            StreamState(held=(*HELLO, {}, _md(None), {"text": "a"})),
        ),
    ],
)
def test_with_more(
    state: StreamState,
    markdown_text: str | None,
    chunks: list[dict] | None,
    expected: StreamState,
):
    assert with_more(state, markdown_text=markdown_text, chunks=chunks) == expected


@pytest.mark.parametrize(
    ("state", "markdown_text", "chunks", "expected"),
    [
        (StreamState(), "Hello", None, StreamState(FINISHING, HELLO)),
        (
            StreamState(held=HELLO, message=OPEN),
            "Rest",
            [TASK],
            StreamState(FINISHING, (*HELLO_REST, TASK), OPEN),
        ),
        # It may end with nothing more.
        (
            StreamState(held=HELLO, message=OPEN),
            None,
            None,
            StreamState(FINISHING, HELLO, OPEN),
        ),
        (StreamState(), "", [], StreamState(FINISHING)),
        # Finishing again after a failure closes the message as it was to be.
        (
            StreamState(FINISHING, HELLO, MAYBE_WHOLE, failed=True),
            None,
            None,
            StreamState(FINISHING, HELLO, MAYBE_WHOLE),
        ),
        # But with more, that did not make the reply whole.
        (
            StreamState(FINISHING, (), MAYBE_WHOLE, failed=True),
            "Hello",
            None,
            StreamState(FINISHING, HELLO, MAYBE_CLOSED_FULL),
        ),
        (
            StreamState(TELLING, is_lost=True, failed=True),
            None,
            None,
            StreamState(FINISHING, is_lost=True),
        ),
    ],
)
def test_finishing(
    state: StreamState,
    markdown_text: str | None,
    chunks: list[dict] | None,
    expected: StreamState,
):
    ending = finishing(
        state, markdown_text=markdown_text, chunks=chunks, metadata=METADATA
    )

    assert ending == expected


@pytest.mark.parametrize(
    ("state", "expected"),
    [
        (StreamState(), StreamState(TELLING)),
        (
            StreamState(Writing(), HELLO, OPEN, failed=True),
            StreamState(TELLING, HELLO, OPEN),
        ),
        (
            StreamState(FINISHING, (TASK,), is_lost=True),
            StreamState(TELLING, (TASK,), is_lost=True),
        ),
        (StreamState(Telling("Other.")), StreamState(TELLING)),
        # A message that may be closed already is closed without the note.
        (
            StreamState(FINISHING, HELLO, MAYBE_WHOLE, failed=True),
            StreamState(TELLING, HELLO, MAYBE_WHOLE_FULL),
        ),
        (
            StreamState(message=MAYBE_CLOSED),
            StreamState(TELLING, message=MAYBE_CLOSED_FULL),
        ),
    ],
)
def test_given_up(state: StreamState, expected: StreamState):
    assert given_up(state, "It failed.") == expected


SHUTDOWN = Telling(SHUTDOWN_TEXT)


@pytest.mark.parametrize(
    ("state", "expected"),
    [
        # There was more to come.
        (
            StreamState(Writing(), HELLO, OPEN, failed=True),
            StreamState(SHUTDOWN, HELLO, OPEN),
        ),
        (
            StreamState(message=MAYBE_CLOSED),
            StreamState(SHUTDOWN, message=MAYBE_CLOSED_FULL),
        ),
        # What there was may be missing.
        (
            StreamState(FINISHING, HELLO, is_lost=True),
            StreamState(SHUTDOWN, HELLO, is_lost=True),
        ),
        # The reply has all it is to have, or its own note.
        (
            StreamState(FINISHING, HELLO, MAYBE_WHOLE, failed=True),
            StreamState(FINISHING, HELLO, MAYBE_WHOLE),
        ),
        (
            StreamState(TELLING, HELLO, is_lost=True, failed=True),
            StreamState(TELLING, HELLO, is_lost=True),
        ),
        (StreamState(Told(), failed=True), StreamState(Told())),
    ],
)
def test_stopped(state: StreamState, expected: StreamState):
    assert stopped(state) == expected


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        (None, None),
        (OPEN, OPEN),
        (FULL, FULL),
        (MAYBE_CLOSED, MAYBE_CLOSED_FULL),
        (MAYBE_WHOLE, MAYBE_WHOLE_FULL),
        (MAYBE_WHOLE_FULL, MAYBE_WHOLE_FULL),
    ],
)
def test_only_to_be_closed(message: Message | None, expected: Message | None):
    assert _only_to_be_closed(message) == expected


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        (None, None),
        (OPEN, OPEN),
        (FULL, FULL),
        (MAYBE_CLOSED, MAYBE_CLOSED_FULL),
        # The reply gets more, so that message does not make it whole.
        (MAYBE_WHOLE, MAYBE_CLOSED_FULL),
        (MAYBE_WHOLE_FULL, MAYBE_CLOSED_FULL),
    ],
)
def test_not_in_doubt(message: Message | None, expected: Message | None):
    assert _not_in_doubt(message) == expected


# --- what is asked of Slack ------------------------------------------------------

ODD_HELD = (*HELLO, {"type": "x"}, *REST)


@pytest.mark.parametrize(
    ("state", "expected"),
    [
        # Writing waits for eight characters, and finishing does not.
        (StreamState(held=HELLO), None),
        (StreamState(held=HELLO_REST), Start(HELLO_REST, ())),
        (StreamState(held=HELLO_REST, message=OPEN), Add(OPEN, HELLO_REST)),
        (StreamState(held=(TASK,), message=OPEN), Add(OPEN, (TASK,))),
        (StreamState(message=OPEN), None),
        (StreamState(FINISHING, HELLO), Start(HELLO, ())),
        (StreamState(FINISHING, HELLO, OPEN), Close(OPEN, HELLO, (), METADATA)),
        (StreamState(FINISHING), None),
        # The note goes in the open message or else in a post.
        (
            StreamState(TELLING, HELLO, OPEN),
            Close(OPEN, (_md("Hello\n\nIt failed."),), (), None),
        ),
        (StreamState(TELLING, HELLO), Post("It failed.")),
        (StreamState(TELLING, HELLO, is_lost=True), Find()),
        (StreamState(Told(), HELLO, OPEN), None),
        # A full message is closed first, as it is.
        (StreamState(Writing(), HELLO, FULL), Close(FULL, (), HELLO, None)),
        (StreamState(FINISHING, HELLO, FULL), Close(FULL, (), HELLO, None)),
        (
            StreamState(TELLING, (), MAYBE_WHOLE_FULL),
            Close(MAYBE_WHOLE_FULL, (), (), None),
        ),
        (StreamState(Told(), HELLO, FULL), Close(FULL, (), HELLO, None)),
        # Nothing goes on after a failure.
        (StreamState(Writing(), HELLO_REST, failed=True), None),
        (StreamState(FINISHING, HELLO, FULL, failed=True), None),
        (StreamState(TELLING, failed=True), None),
        # An odd chunk goes to Slack as it came, however little there is.
        (StreamState(held=ODD_HELD), Start(ODD_HELD, ())),
        (StreamState(held=ODD_HELD, message=OPEN), Add(OPEN, ODD_HELD)),
        (StreamState(FINISHING, ODD_HELD), Start(ODD_HELD, ())),
        (
            StreamState(TELLING, ODD_HELD, OPEN),
            Close(OPEN, (*HELLO, {"type": "x"}, _md("Rest\n\nIt failed.")), (), None),
        ),
        # A goal that is none of those there are.
        (StreamState(cast("Never", None), HELLO_REST, OPEN), None),
        (StreamState(cast("Never", "x"), HELLO_REST), None),
    ],
)
def test_next_step(state: StreamState, expected: Step | None):
    assert next_step(state, 8) == expected


@pytest.mark.parametrize("goal", [None, "x", 1, {}])
def test_step_to_nowhere(goal: Never):
    assert _step_to_nowhere(goal) is None


@pytest.mark.parametrize(
    ("state", "buffer_size", "expected"),
    [
        (StreamState(), 1, None),
        (StreamState(message=OPEN), 1, None),
        (StreamState(held=HELLO), 6, None),
        (StreamState(held=HELLO), 5, Start(HELLO, ())),
        (StreamState(held=HELLO, message=OPEN), 6, None),
        (StreamState(held=HELLO, message=OPEN), 5, Add(OPEN, HELLO)),
        # A task update does not wait.
        (StreamState(held=(TASK,)), 1000, Start((TASK,), ())),
        (StreamState(held=(TASK,), message=OPEN), 1000, Add(OPEN, (TASK,))),
        # A new message opens with the code block that goes on.
        (
            StreamState(held=HELLO, opening="```\n"),
            1,
            Start((_md("```\nHello"),), ()),
        ),
        # A message ends at a break only when something follows.
        (
            StreamState(held=(_md(PARAGRAPH),)),
            1,
            Start((_md(PARAGRAPH),), ()),
        ),
        (
            StreamState(held=(_md(PARAGRAPH + "Rest"),)),
            20_000,
            Start((_md(PARAGRAPH),), REST),
        ),
        (
            StreamState(held=(_md(PARAGRAPH), TASK), message=OPEN),
            1,
            Close(OPEN, (_md(PARAGRAPH),), (TASK,), None),
        ),
    ],
)
def test_step_to_write(state: StreamState, buffer_size: int, expected: Step | None):
    assert _step_to_write(state, buffer_size) == expected


@pytest.mark.parametrize(
    ("state", "expected"),
    [
        (StreamState(FINISHING), None),
        (StreamState(FINISHING, HELLO), Start(HELLO, ())),
        (StreamState(FINISHING, (TASK,)), Start((TASK,), ())),
        (StreamState(FINISHING, (), OPEN), Close(OPEN, (), (), METADATA)),
        (StreamState(FINISHING, HELLO, OPEN), Close(OPEN, HELLO, (), METADATA)),
        (StreamState(FINISHING, (TASK,), OPEN), Close(OPEN, (TASK,), (), METADATA)),
        # A message ends at a break only when something follows, and only the
        # last one keeps the metadata.
        (
            StreamState(FINISHING, (_md(PARAGRAPH),), OPEN),
            Close(OPEN, (_md(PARAGRAPH),), (), METADATA),
        ),
        (
            StreamState(FINISHING, (_md(PARAGRAPH + "Rest"),), OPEN),
            Close(OPEN, (_md(PARAGRAPH),), REST, None),
        ),
        (
            StreamState(FINISHING, (_md(PARAGRAPH), TASK)),
            Start((_md(PARAGRAPH),), (TASK,)),
        ),
    ],
)
def test_step_to_finish(state: StreamState, expected: Step | None):
    assert _step_to_finish(state, METADATA) == expected


@pytest.mark.parametrize(
    ("state", "expected"),
    [
        (StreamState(), Post("It failed.")),
        # Nothing was shown yet, so the note is all that is.
        (StreamState(held=(*HELLO, TASK)), Post("It failed.")),
        (StreamState(is_lost=True), Find()),
        (StreamState(held=HELLO, is_lost=True), Find()),
        (StreamState(message=OPEN), Close(OPEN, NOTE, (), None)),
        (
            StreamState(held=HELLO, message=OPEN),
            Close(OPEN, (_md("Hello\n\nIt failed."),), (), None),
        ),
        (
            StreamState(held=(*HELLO, TASK), message=OPEN, is_lost=True),
            Close(OPEN, (*HELLO, TASK, *NOTE), (), None),
        ),
    ],
)
def test_step_to_tell(state: StreamState, expected: Step):
    assert _step_to_tell(state, "It failed.") == expected


@pytest.mark.parametrize(
    ("state", "expected"),
    [
        (StreamState(), Start(HELLO, REST)),
        (StreamState(opening="```\n"), Start((_md("```\nHello"),), REST)),
        (StreamState(message=OPEN), Close(OPEN, HELLO, REST, None)),
        (StreamState(FINISHING, message=OPEN), Close(OPEN, HELLO, REST, None)),
    ],
)
def test_step_past_break(state: StreamState, expected: Step):
    assert _step_past_break(state, HELLO, REST) == expected


# --- what an answer changes -----------------------------------------------------


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (_error({"ok": False, "error": "msg_too_long"}), Outcome.FULL),
        (
            _error({"ok": False, "error": "message_not_in_streaming_state"}),
            Outcome.CLOSED,
        ),
        (_error({"ok": False, "error": "ratelimited"}), Outcome.REFUSED),
        (_error({"ok": False, "error": "channel_not_found"}), Outcome.REFUSED),
        # It was never sent.
        (SlackRequestError("not sent"), Outcome.REFUSED),
        (ValueError(), Outcome.REFUSED),
        # Slack may have done it before it failed.
        (_error({"ok": False, "error": "internal_error"}), Outcome.UNANSWERED),
        (_error({"ok": False, "error": "fatal_error"}), Outcome.UNANSWERED),
        (SlackApiError("A gateway's page", _error({}).response), Outcome.UNANSWERED),
        (aiohttp.ServerDisconnectedError(), Outcome.UNANSWERED),
        (TimeoutError(), Outcome.UNANSWERED),
        # It does not say which message it made.
        (NoTimestampError(), Outcome.UNANSWERED),
    ],
)
def test_read_outcome(error: Exception, expected: Outcome):
    assert read_outcome(error) is expected


@pytest.mark.parametrize(
    ("state", "step", "outcome", "ts", "expected"),
    [
        (
            StreamState(held=HELLO),
            Start(HELLO, ()),
            Outcome.TAKEN,
            "2.0",
            StreamState(message=Message("2.0", "Hello")),
        ),
        (
            StreamState(held=HELLO, message=OPEN),
            Add(OPEN, HELLO),
            Outcome.TAKEN,
            None,
            StreamState(message=Message("1.0", "Before. Hello")),
        ),
        (
            StreamState(FINISHING, HELLO, OPEN),
            Close(OPEN, HELLO, (), METADATA),
            Outcome.TAKEN,
            None,
            StreamState(FINISHING),
        ),
        # A message looked for is found or let go.
        (
            StreamState(TELLING, HELLO, is_lost=True),
            Find(),
            Outcome.TAKEN,
            "2.0",
            StreamState(TELLING, HELLO, Message("2.0")),
        ),
        (
            StreamState(TELLING, is_lost=True),
            Find(),
            Outcome.TAKEN,
            None,
            StreamState(TELLING),
        ),
        (
            StreamState(TELLING, is_lost=True),
            Find(),
            Outcome.REFUSED,
            None,
            StreamState(TELLING),
        ),
        (
            StreamState(TELLING, is_lost=True),
            Find(),
            Outcome.UNANSWERED,
            None,
            StreamState(TELLING),
        ),
        # A note is posted once whatever comes of it.
        (
            StreamState(TELLING),
            Post("It failed."),
            Outcome.TAKEN,
            "2.0",
            StreamState(Told()),
        ),
        (
            StreamState(TELLING),
            Post("It failed."),
            Outcome.FULL,
            None,
            StreamState(Told(), failed=True),
        ),
        (
            StreamState(TELLING),
            Post("It failed."),
            Outcome.CLOSED,
            None,
            StreamState(Told(), failed=True),
        ),
        (
            StreamState(TELLING),
            Post("It failed."),
            Outcome.REFUSED,
            None,
            StreamState(Told(), failed=True),
        ),
        (
            StreamState(TELLING),
            Post("It failed."),
            Outcome.UNANSWERED,
            None,
            StreamState(Told(), failed=True),
        ),
        # A step that is none of those there are ends the reply as failed.
        (
            StreamState(FINISHING, HELLO, OPEN),
            None,
            Outcome.TAKEN,
            None,
            StreamState(FINISHING, (), OPEN, failed=True),
        ),
        (
            StreamState(held=HELLO),
            "x",
            Outcome.TAKEN,
            "2.0",
            StreamState(failed=True),
        ),
    ],
)
def test_after(
    state: StreamState,
    step: Step,
    outcome: Outcome,
    ts: str | None,
    expected: StreamState,
):
    assert after(state, step, outcome, ts=ts) == expected


@pytest.mark.parametrize(
    ("state", "unknown", "expected"),
    [
        (StreamState(held=HELLO), None, StreamState(failed=True)),
        (
            StreamState(FINISHING, (*HELLO, TASK), OPEN),
            "x",
            StreamState(FINISHING, (), OPEN, failed=True),
        ),
        (
            StreamState(TELLING, is_lost=True),
            1,
            StreamState(TELLING, is_lost=True, failed=True),
        ),
        (StreamState(failed=True), {}, StreamState(failed=True)),
    ],
)
def test_after_unknown(state: StreamState, unknown: Never, expected: StreamState):
    assert _after_unknown(state, unknown) == expected


OPENING_CODE = StreamState(held=HELLO_REST, opening="```\n")
START = Start(HELLO, REST)


@pytest.mark.parametrize(
    ("outcome", "expected"),
    [
        (Outcome.TAKEN, StreamState(held=REST, message=Message("2.0", "Hello"))),
        (
            Outcome.REFUSED,
            StreamState(held=HELLO_REST, opening="```\n", failed=True),
        ),
        # What it was to open with may be there, so it is not sent again.
        (
            Outcome.UNANSWERED,
            StreamState(held=REST, opening="```\n", is_lost=True, failed=True),
        ),
    ],
)
def test_after_start(outcome: Outcome, expected: StreamState):
    assert _after_start(OPENING_CODE, START, outcome, "2.0") == expected


IN_CODE = Message("1.0", "```py\ncode\n")


HOLDING = StreamState(held=HELLO, message=OPEN)
ADD = Add(OPEN, HELLO)


@pytest.mark.parametrize(
    ("state", "step", "outcome", "expected"),
    [
        (
            HOLDING,
            ADD,
            Outcome.TAKEN,
            StreamState(message=Message("1.0", "Before. Hello")),
        ),
        (HOLDING, ADD, Outcome.FULL, StreamState(held=HELLO, message=FULL)),
        # What it did not take goes on after it, in the code block it was in.
        (HOLDING, ADD, Outcome.CLOSED, StreamState(held=HELLO)),
        (
            StreamState(held=HELLO, message=IN_CODE),
            Add(IN_CODE, HELLO),
            Outcome.CLOSED,
            StreamState(held=HELLO, opening="```py\n"),
        ),
        (
            HOLDING,
            ADD,
            Outcome.REFUSED,
            StreamState(held=HELLO, message=OPEN, failed=True),
        ),
        # It may be there already.
        (HOLDING, ADD, Outcome.UNANSWERED, StreamState(message=OPEN, failed=True)),
        # What is none of the outcomes there are.
        (HOLDING, ADD, None, StreamState(message=OPEN, failed=True)),
        (HOLDING, ADD, "x", StreamState(message=OPEN, failed=True)),
    ],
)
def test_after_add(
    state: StreamState, step: Add, outcome: Outcome, expected: StreamState
):
    assert _after_add(state, step, outcome) == expected


@pytest.mark.parametrize(
    ("state", "step", "outcome", "expected"),
    [
        (
            StreamState(held=HELLO_REST, message=OPEN),
            Close(OPEN, HELLO, REST, None),
            Outcome.TAKEN,
            StreamState(held=REST),
        ),
        # Slack closed it itself, without this.
        (
            StreamState(held=HELLO_REST, message=OPEN),
            Close(OPEN, HELLO, REST, None),
            Outcome.CLOSED,
            StreamState(held=HELLO_REST),
        ),
        # An earlier close, which got no answer, went through with it.
        (
            StreamState(held=HELLO_REST, message=MAYBE_CLOSED),
            Close(MAYBE_CLOSED, HELLO, REST, None),
            Outcome.CLOSED,
            StreamState(held=REST),
        ),
        (
            StreamState(FINISHING, HELLO, MAYBE_WHOLE),
            Close(MAYBE_WHOLE, HELLO, (), METADATA),
            Outcome.CLOSED,
            StreamState(FINISHING),
        ),
        # A reply found whole after all gets no note.
        (
            StreamState(TELLING, HELLO, MAYBE_WHOLE_FULL),
            Close(MAYBE_WHOLE_FULL, (), HELLO, None),
            Outcome.CLOSED,
            StreamState(Told(), HELLO),
        ),
        (
            StreamState(TELLING, HELLO, MAYBE_CLOSED_FULL),
            Close(MAYBE_CLOSED_FULL, (), HELLO, None),
            Outcome.CLOSED,
            StreamState(TELLING, HELLO),
        ),
        # One that is too long is closed with nothing. It is open, then, whatever
        # an earlier close left in doubt.
        (
            StreamState(FINISHING, HELLO, OPEN),
            Close(OPEN, HELLO, (), METADATA),
            Outcome.FULL,
            StreamState(FINISHING, HELLO, FULL),
        ),
        (
            StreamState(TELLING, HELLO, replace(OPEN, doubt=Doubt.CLOSED)),
            Close(replace(OPEN, doubt=Doubt.CLOSED), HELLO, (), None),
            Outcome.FULL,
            StreamState(TELLING, HELLO, FULL),
        ),
        (
            StreamState(FINISHING, HELLO, replace(OPEN, doubt=Doubt.WHOLE)),
            Close(replace(OPEN, doubt=Doubt.WHOLE), HELLO, (), METADATA),
            Outcome.FULL,
            StreamState(FINISHING, HELLO, FULL),
        ),
        # One that failed is to be closed again.
        (
            StreamState(FINISHING, HELLO, OPEN),
            Close(OPEN, HELLO, (), METADATA),
            Outcome.REFUSED,
            StreamState(FINISHING, HELLO, replace(OPEN, closes=1)),
        ),
        (
            StreamState(FINISHING, HELLO, OPEN),
            Close(OPEN, HELLO, (), METADATA),
            Outcome.UNANSWERED,
            StreamState(FINISHING, HELLO, MAYBE_WHOLE),
        ),
        (
            StreamState(held=HELLO, message=FULL),
            Close(FULL, (), HELLO, None),
            Outcome.FULL,
            StreamState(held=HELLO, message=replace(FULL, closes=1)),
        ),
    ],
)
def test_after_close(
    state: StreamState, step: Close, outcome: Outcome, expected: StreamState
):
    assert _after_close(state, step, outcome) == expected


@pytest.mark.parametrize(
    ("state", "step", "expected"),
    [
        (
            StreamState(Writing(), HELLO_REST, OPEN),
            Close(OPEN, HELLO, REST, None),
            StreamState(Writing(), REST),
        ),
        (
            StreamState(FINISHING, HELLO, OPEN),
            Close(OPEN, HELLO, (), METADATA),
            StreamState(FINISHING),
        ),
        # The code block it ends in goes on in the next one.
        (
            StreamState(Writing(), (_md("```py\naRest"),), OPEN),
            Close(Message("1.0", "Text\n"), (_md("```py\na\n"),), REST, None),
            StreamState(Writing(), REST, opening="```py\n"),
        ),
        # The note is told once a message closed with it.
        (
            StreamState(TELLING, HELLO, OPEN),
            Close(OPEN, (_md("Hello\n\nIt failed."),), (), None),
            StreamState(Told()),
        ),
        # A full one closes without it.
        (
            StreamState(TELLING, HELLO, FULL),
            Close(FULL, (), HELLO, None),
            StreamState(TELLING, HELLO),
        ),
    ],
)
def test_closed_with(state: StreamState, step: Close, expected: StreamState):
    assert _closed_with(state, step) == expected


ONCE = replace(FULL, closes=1)
TWICE = replace(FULL, closes=2)
OPEN_TWICE = replace(OPEN, closes=2)
OPEN_TWICE_IN_DOUBT = replace(OPEN, closes=2, doubt=Doubt.CLOSED)


@pytest.mark.parametrize(
    ("state", "step", "outcome", "expected"),
    [
        # It is tried three times in all.
        (
            StreamState(Writing(), HELLO, FULL),
            Close(FULL, (), HELLO, None),
            Outcome.REFUSED,
            StreamState(Writing(), HELLO, ONCE),
        ),
        (
            StreamState(Writing(), HELLO, ONCE),
            Close(ONCE, (), HELLO, None),
            Outcome.REFUSED,
            StreamState(Writing(), HELLO, TWICE),
        ),
        (
            StreamState(Writing(), HELLO, TWICE),
            Close(TWICE, (), HELLO, None),
            Outcome.REFUSED,
            StreamState(Writing(), HELLO, FULL, failed=True),
        ),
        (
            StreamState(FINISHING, HELLO, TWICE),
            Close(TWICE, (), HELLO, None),
            Outcome.FULL,
            StreamState(FINISHING, HELLO, FULL, failed=True),
        ),
        (
            StreamState(FINISHING, HELLO, ONCE),
            Close(ONCE, (), HELLO, None),
            Outcome.UNANSWERED,
            StreamState(FINISHING, HELLO, replace(TWICE, doubt=Doubt.CLOSED)),
        ),
        (
            StreamState(FINISHING, HELLO, TWICE),
            Close(TWICE, (), HELLO, None),
            Outcome.UNANSWERED,
            StreamState(
                FINISHING, HELLO, replace(FULL, doubt=Doubt.CLOSED), failed=True
            ),
        ),
        # Then a message is left, when the note is to be told, for a post.
        (
            StreamState(TELLING, HELLO, ONCE),
            Close(ONCE, (), HELLO, None),
            Outcome.REFUSED,
            StreamState(TELLING, HELLO, TWICE),
        ),
        (
            StreamState(TELLING, HELLO, TWICE),
            Close(TWICE, (), HELLO, None),
            Outcome.REFUSED,
            StreamState(TELLING, HELLO),
        ),
        (
            StreamState(TELLING, HELLO, OPEN_TWICE),
            Close(OPEN_TWICE, (_md("Hello\n\nIt failed."),), (), None),
            Outcome.UNANSWERED,
            StreamState(TELLING, HELLO),
        ),
        # What was refused is still to be sent, but for a task update.
        (
            StreamState(held=(*HELLO_REST, TASK), message=OPEN_TWICE),
            Close(OPEN_TWICE, HELLO, (*REST, TASK), None),
            Outcome.REFUSED,
            StreamState(held=HELLO_REST, message=OPEN, failed=True),
        ),
        # What may be there is not sent again. What is left goes in the next
        # message, so this one takes no more.
        (
            StreamState(held=HELLO_REST, message=OPEN_TWICE),
            Close(OPEN_TWICE, HELLO, REST, None),
            Outcome.UNANSWERED,
            StreamState(
                held=REST, message=replace(FULL, doubt=Doubt.CLOSED), failed=True
            ),
        ),
        (
            StreamState(held=HELLO_REST, message=OPEN_TWICE_IN_DOUBT),
            Close(OPEN_TWICE_IN_DOUBT, HELLO, REST, None),
            Outcome.REFUSED,
            StreamState(
                held=REST, message=replace(FULL, doubt=Doubt.CLOSED), failed=True
            ),
        ),
        (
            StreamState(FINISHING, HELLO, OPEN_TWICE),
            Close(OPEN_TWICE, HELLO, (), METADATA),
            Outcome.UNANSWERED,
            StreamState(FINISHING, (), replace(OPEN, doubt=Doubt.WHOLE), failed=True),
        ),
    ],
)
def test_after_failed_close(
    state: StreamState, step: Close, outcome: Outcome, expected: StreamState
):
    assert _after_failed_close(state, step, outcome) == expected


@pytest.mark.parametrize(
    ("state", "step", "outcome", "expected"),
    [
        # Only what the reply was to end with makes it whole.
        (
            StreamState(FINISHING),
            Close(OPEN, HELLO, (), METADATA),
            Outcome.UNANSWERED,
            Doubt.WHOLE,
        ),
        (
            StreamState(FINISHING),
            Close(OPEN, HELLO, REST, None),
            Outcome.UNANSWERED,
            Doubt.CLOSED,
        ),
        (
            StreamState(FINISHING),
            Close(FULL, (), (), None),
            Outcome.UNANSWERED,
            Doubt.CLOSED,
        ),
        (
            StreamState(Writing()),
            Close(OPEN, HELLO, REST, None),
            Outcome.UNANSWERED,
            Doubt.CLOSED,
        ),
        (
            StreamState(TELLING),
            Close(OPEN, NOTE, (), None),
            Outcome.UNANSWERED,
            Doubt.CLOSED,
        ),
        # And only while every such close had the last of the reply.
        (
            StreamState(FINISHING),
            Close(MAYBE_WHOLE, HELLO, (), METADATA),
            Outcome.UNANSWERED,
            Doubt.WHOLE,
        ),
        (
            StreamState(FINISHING),
            Close(MAYBE_CLOSED, HELLO, (), METADATA),
            Outcome.UNANSWERED,
            Doubt.CLOSED,
        ),
        (
            StreamState(TELLING),
            Close(MAYBE_WHOLE_FULL, (), (), None),
            Outcome.UNANSWERED,
            Doubt.CLOSED,
        ),
        # A close that Slack refused leaves things as they were.
        (
            StreamState(FINISHING),
            Close(OPEN, HELLO, (), METADATA),
            Outcome.REFUSED,
            Doubt.NONE,
        ),
        (
            StreamState(Writing()),
            Close(MAYBE_CLOSED, HELLO, REST, None),
            Outcome.REFUSED,
            Doubt.CLOSED,
        ),
        (
            StreamState(FINISHING),
            Close(MAYBE_WHOLE, HELLO, (), METADATA),
            Outcome.REFUSED,
            Doubt.WHOLE,
        ),
    ],
)
def test_doubt_after(
    state: StreamState, step: Close, outcome: Outcome, expected: Doubt
):
    assert _doubt_after(state, step, outcome) is expected


@pytest.mark.parametrize(
    ("state", "held", "expected"),
    [
        (StreamState(held=HELLO_REST), REST, StreamState(held=REST, failed=True)),
        (StreamState(held=HELLO), (), StreamState(failed=True)),
        (
            StreamState(FINISHING, HELLO, OPEN, "```\n", is_lost=True),
            HELLO,
            StreamState(FINISHING, HELLO, OPEN, "```\n", is_lost=True, failed=True),
        ),
        # A task update is not held, since it would have the note refused too.
        (StreamState(), (TASK,), StreamState(failed=True)),
        (
            StreamState(),
            (*HELLO, TASK, *REST),
            StreamState(held=HELLO_REST, failed=True),
        ),
    ],
)
def test_failed(state: StreamState, held: Chunks, expected: StreamState):
    assert _failed(state, held) == expected


@pytest.mark.parametrize(
    ("state", "text", "expected"),
    [
        (StreamState(held=HELLO, message=OPEN), "text", StreamState(held=HELLO)),
        (StreamState(TELLING, message=FULL), "", StreamState(TELLING)),
        # Slack closes the code block it ends in, and the next one opens it again.
        (StreamState(message=OPEN), "```py\ncode", StreamState(opening="```py\n")),
        (
            StreamState(message=OPEN, opening="~~~\n"),
            "```\na\n```\n",
            StreamState(),
        ),
        (
            StreamState(FINISHING, HELLO, OPEN, is_lost=True, failed=True),
            "text",
            StreamState(FINISHING, HELLO, is_lost=True, failed=True),
        ),
    ],
)
def test_moved_on(state: StreamState, text: str, expected: StreamState):
    assert _moved_on(state, text) == expected


# --- the parts the steps are made of -------------------------------------------


@pytest.mark.parametrize(
    ("state", "chunks", "expected"),
    [
        (StreamState(), HELLO, Start(HELLO, REST)),
        (StreamState(), (), Start((), REST)),
        # It opens with the code block that goes on.
        (
            StreamState(opening="```py\n"),
            (*HELLO, TASK),
            Start((_md("```py\nHello"), TASK), REST),
        ),
        (
            StreamState(opening="```py\n"),
            (TASK, *HELLO),
            Start((_md("```py\n"), TASK, *HELLO), REST),
        ),
        (StreamState(opening="```py\n"), (), Start((_md("```py\n"),), REST)),
    ],
)
def test_start(state: StreamState, chunks: Chunks, expected: Start):
    assert _start(state, chunks, REST) == expected


@pytest.mark.parametrize(
    ("state", "expected"),
    [
        (StreamState(), ((), ())),
        (StreamState(held=(*HELLO, TASK)), ((*HELLO, TASK), ())),
        (
            StreamState(held=(_md(PARAGRAPH + "More."), TASK)),
            ((_md(PARAGRAPH),), (_md("More."), TASK)),
        ),
        (StreamState(held=(_md(PARAGRAPH), TASK)), ((_md(PARAGRAPH),), (TASK,))),
        # Nothing is left when the break comes last.
        (StreamState(held=(_md(PARAGRAPH),)), ((_md(PARAGRAPH),), ())),
        # Only the Markdown that comes first is parted.
        (
            StreamState(held=(TASK, _md(PARAGRAPH + "More."))),
            ((TASK, _md(PARAGRAPH + "More.")), ()),
        ),
        # What the message has already counts.
        (
            StreamState(
                held=(_md("\n\nMore."),), message=Message("1.0", "word " * 2000)
            ),
            ((_md("\n\n"),), (_md("More."),)),
        ),
        (
            StreamState(
                held=(_md("More.\n\nRest."),),
                message=Message("1.0", PARAGRAPH + "So. "),
            ),
            ((_md("More.\n\n"),), (_md("Rest."),)),
        ),
        (
            StreamState(
                held=(_md("More.\n\nRest."),), message=Message("1.0", "word " * 10)
            ),
            ((_md("More.\n\nRest."),), ()),
        ),
        # And so does a code block it is in, or one that goes on in a new one.
        (
            StreamState(held=(_md("more\nrest\n"),), message=Message("1.0", CODE)),
            ((), (_md("more\nrest\n"),)),
        ),
        (
            StreamState(held=(_md("more\nrest\n"),), message=Message("1.0", CODE[:-1])),
            ((_md("more\n"),), (_md("rest\n"),)),
        ),
        (
            StreamState(held=(_md("code\n" * 1999 + "rest\n"),), opening="```py\n"),
            ((_md("code\n" * 1999),), (_md("rest\n"),)),
        ),
    ],
)
def test_until_break(state: StreamState, expected: tuple[Chunks, Chunks]):
    assert _until_break(state) == expected


@pytest.mark.parametrize(
    ("held", "buffer_size", "expected"),
    [
        (HELLO, 4, True),
        (HELLO, 5, True),
        (HELLO, 6, False),
        ((), 1, False),
        ((), 0, False),
        # A task update is sent at once, and so is an odd chunk.
        ((TASK,), 1000, True),
        ((*HELLO, TASK), 1000, True),
        ((TASK, *HELLO), 1000, True),
        ((*HELLO, {}), 1000, True),
    ],
)
def test_is_due(held: Chunks, buffer_size: int, expected: bool):
    assert _is_due(held, buffer_size) is expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [("a\n", ({"type": "markdown_text", "text": "a\n"},)), ("", ())],
)
def test_markdown(text: str, expected: Chunks):
    assert _markdown(text) == expected


@pytest.mark.parametrize(
    ("chunk", "expected"),
    [
        ({"type": "markdown_text", "text": "二行\n目"}, "二行\n目"),
        ({"type": "markdown_text", "text": ""}, ""),
        (TASK, None),
        # What is no Markdown to read, however like it.
        ({}, None),
        ({"type": "markdown_text"}, None),
        ({"text": "a"}, None),
        ({"type": "markdown_text", "text": None}, None),
        ({"type": "markdown_text", "text": 1}, None),
        ({"type": "markdown_text", "text": ["a"]}, None),
        ({"type": "markdown_text", "text": {"a": 1}}, None),
        ({"type": None, "text": "a"}, None),
        ({"type": 1, "text": "a"}, None),
        ({"type": ["markdown_text"], "text": "a"}, None),
        ({"type": {}, "text": "a"}, None),
        ({"type": "x", "text": "a"}, None),
    ],
)
def test_markdown_in(chunk: dict, expected: str | None):
    assert _markdown_in(chunk) == expected


@pytest.mark.parametrize(
    ("chunks", "expected"),
    [
        ((), ""),
        ((TASK,), ""),
        (HELLO, "Hello"),
        ((TASK, _md("a"), TASK, _md("b\n")), "ab\n"),
        ((_md("a"), _md(None), {"text": "b"}), "a"),
    ],
)
def test_text_of(chunks: Chunks, expected: str):
    assert _text_of(chunks) == expected


@pytest.mark.parametrize(
    ("chunks", "more", "expected"),
    [
        # Markdown that meets is made one.
        (HELLO, REST, HELLO_REST),
        ((TASK, *HELLO), (*REST, TASK), (TASK, *HELLO_REST, TASK)),
        # Anything else stays as it is, in order.
        ((*HELLO, TASK), REST, (*HELLO, TASK, *REST)),
        (HELLO, (TASK, *REST), (*HELLO, TASK, *REST)),
        ((TASK,), (TASK, TASK), (TASK, TASK, TASK)),
        (HELLO, ({"text": "a"},), (*HELLO, {"text": "a"})),
        ((_md(None),), HELLO, (_md(None), *HELLO)),
        (HELLO, (), HELLO),
        ((), HELLO, HELLO),
        ((), (), ()),
    ],
)
def test_joined(chunks: Chunks, more: Chunks, expected: Chunks):
    assert _joined(chunks, more) == expected


STREAMING_1 = {"ts": "1.0", "streaming_state": "in_progress"}
STREAMING_2 = {"ts": "2.0", "streaming_state": "in_progress"}
COMPLETED_3 = {"ts": "3.0", "streaming_state": "completed"}
PLAIN_4 = {"ts": "4.0"}
HOLDS_1 = StreamState(message=Message("1.0"))
HOLDS_2 = StreamState(message=Message("2.0"))


@pytest.mark.parametrize(
    ("messages", "states", "expected"),
    [
        # The newest still streaming.
        ([STREAMING_1, STREAMING_2, COMPLETED_3, PLAIN_4], [], "2.0"),
        ([COMPLETED_3, PLAIN_4], [], None),
        ([], [], None),
        # That no reply is written into.
        ([STREAMING_1, STREAMING_2], [HOLDS_2, StreamState()], "1.0"),
        ([STREAMING_1, STREAMING_2], [HOLDS_1], "2.0"),
        ([STREAMING_1, STREAMING_2], [HOLDS_1, HOLDS_2], None),
        ([STREAMING_1], [StreamState()], "1.0"),
        # One that does not say its time cannot be told apart.
        (
            [
                STREAMING_1,
                {"streaming_state": "in_progress"},
                {"streaming_state": "in_progress", "ts": 9.0},
            ],
            [],
            "1.0",
        ),
        ([{"streaming_state": "in_progress"}], [], None),
    ],
)
def test_unheld_streaming_message(
    messages: list[dict], states: list[StreamState], expected: str | None
):
    assert unheld_streaming_message(messages, states) == expected
