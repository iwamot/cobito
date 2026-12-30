from __future__ import annotations

from dataclasses import replace
from itertools import product
from typing import Never, cast

import aiohttp
from slack_sdk.errors import SlackApiError, SlackRequestError
from test_errors_logic import _error

from cobito._fields_logic import NoTimestampError
from cobito._markdown_logic import SOFT_MESSAGE_LENGTH, note_after_reply
from cobito._stream_logic import (
    MAX_CLOSES,
    Add,
    Close,
    Doubt,
    Find,
    Finishing,
    Goal,
    Message,
    Outcome,
    Post,
    Start,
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

NOTE = "The reply failed."
METADATA = {"event_type": "cut", "event_payload": {}}
TASK = {"type": "task_update", "id": "t1", "title": "Search", "status": "complete"}
BUFFER = 8


def text_of(chunks: tuple[dict, ...]) -> str:
    return "".join(c["text"] for c in chunks if c["type"] == "markdown_text")


PARAGRAPH = "word " * (SOFT_MESSAGE_LENGTH // 5) + "\n\n"
CODE = "```py\n" + "code\n" * (SOFT_MESSAGE_LENGTH // 5)


# --- what the app does to a reply ----------------------------------------------


def markdown(text: str) -> dict:
    return {"type": "markdown_text", "text": text}


HELD: list[tuple[dict, ...]] = [
    (),
    (markdown("Hello"),),
    (TASK,),
    (markdown("Hello"), TASK),
]
OPEN = Message("1.0", "Before. ")
MESSAGES = [
    OPEN,
    replace(OPEN, is_full=True),
    replace(OPEN, closes=1, doubt=Doubt.CLOSED),
    replace(OPEN, closes=1, doubt=Doubt.WHOLE),
    replace(OPEN, closes=1, doubt=Doubt.WHOLE, is_full=True),
]
GOALS: list[Goal] = [Writing(), Finishing(METADATA), Telling(NOTE), Told()]
STATES = [
    StreamState(goal, held, message, "", is_lost, failed)
    for goal, held, message in product(GOALS, HELD, [None, *MESSAGES])
    for is_lost, failed in product((False, True), repeat=2)
]
MORE: list[tuple[str | None, list[dict] | None]] = [
    ("More.", None),
    (None, [TASK]),
    ("More.", [TASK]),
]


def test_more_goes_after_what_is_held():
    for state, (text, chunks) in product(STATES, MORE):
        more = with_more(state, markdown_text=text, chunks=chunks)
        given = (*_markdown(text or ""), *(chunks or ()))
        assert more.held == _joined(state.held, given)
        assert (more.goal, more.failed) == (Writing(), False)
        # One that may be closed already is closed first, the rest going on
        # after it.
        assert more.message == _not_in_doubt(state.message)
        assert (more.is_lost, more.opening) == (state.is_lost, state.opening)


def test_nothing_more_changes_nothing():
    for state, text, chunks in product(STATES, (None, ""), (None, [])):
        assert with_more(state, markdown_text=text, chunks=chunks) == state


def test_a_reply_to_finish_holds_its_end():
    for state, (text, chunks) in product(STATES, [*MORE, (None, None), ("", [])]):
        ending = finishing(state, markdown_text=text, chunks=chunks, metadata=METADATA)
        more = with_more(state, markdown_text=text, chunks=chunks)
        assert ending == replace(more, goal=Finishing(METADATA), failed=False)


def test_a_reply_that_is_given_up_is_to_be_told_so():
    for state in STATES:
        given = given_up(state, "Other.")
        assert (given.goal, given.failed) == (Telling("Other."), False)
        assert (given.held, given.is_lost) == (state.held, state.is_lost)
        # One that may be closed already is closed without the note.
        assert given.message == _only_to_be_closed(state.message)


def test_a_reply_with_more_to_come_or_a_part_missing_is_given_up_when_stopped():
    for state in STATES:
        match state.goal:
            case Writing():
                needs_note = True
            case Finishing():
                needs_note = state.is_lost
            case _:
                needs_note = False
        assert stopped(state) == (
            given_up(state, SHUTDOWN_TEXT)
            if needs_note
            else replace(state, failed=False)
        )


def test_only_a_message_that_may_be_closed_already_is_closed_as_it_is():
    assert _only_to_be_closed(None) is None
    assert _not_in_doubt(None) is None
    for message in MESSAGES:
        if message.doubt is Doubt.NONE:
            assert _only_to_be_closed(message) == _not_in_doubt(message) == message
        else:
            full = replace(message, is_full=True)
            assert _only_to_be_closed(message) == full
            # The reply gets more, so that message does not make it whole.
            assert _not_in_doubt(message) == replace(full, doubt=Doubt.CLOSED)


# --- what is asked of Slack ------------------------------------------------------


def test_a_step_carries_all_that_is_held_and_adds_nothing_to_a_full_message():
    for state, buffer_size in product(STATES, (1, 6)):
        step = next_step(state, buffer_size)
        case = (state, step)
        assert step is None or not state.failed, case
        match step:
            case Start():
                assert state.message is None, case
                assert (*step.chunks, *step.rest) == state.held, case
            case Add():
                assert (step.message, step.chunks) == (state.message, state.held), case
                assert not step.message.is_full, case
            case Close():
                assert step.message == state.message, case
                assert not (step.message.is_full and step.chunks), case
                carried = (*step.chunks, *step.rest)
                assert text_of(carried).startswith(text_of(state.held)), case
                assert carried.count(TASK) == state.held.count(TASK), case
            case Find() | Post():
                assert state.message is None, case


def test_a_reply_goes_on_until_nothing_is_left_to_ask():
    for state in STATES:
        if next_step(state, 1) is not None or state.failed:
            continue
        assert state.goal == Told() or state.message is None or not state.held, state
        assert not isinstance(state.goal, Telling), state


def test_a_message_ends_at_a_break_only_when_something_follows():
    for message in (None, OPEN):
        state = StreamState(message=message)
        whole = replace(state, held=(markdown(PARAGRAPH),))
        assert next_step(whole, BUFFER) == (
            Start(whole.held, ()) if message is None else Add(message, whole.held)
        )
        for more in ((markdown(PARAGRAPH + "More."),), (markdown(PARAGRAPH), TASK)):
            rest = (markdown("More."),) if more[-1] != TASK else (TASK,)
            now = (markdown(PARAGRAPH),)
            expected = _step_past_break(state, now, rest)
            for goal in (Writing(), Finishing(METADATA)):
                going = replace(state, goal=goal, held=more)
                assert next_step(going, BUFFER) == expected
            assert expected == (
                Start(now, rest) if message is None else Close(message, now, rest, None)
            )


def test_writing_waits_for_enough_and_finishing_does_not():
    hello = (markdown("Hello"),)
    for held, message, written, finished in (
        ((), None, None, None),
        ((), OPEN, None, Close(OPEN, (), (), METADATA)),
        (hello, None, None, Start(hello, ())),
        (hello, OPEN, None, Close(OPEN, hello, (), METADATA)),
        ((TASK,), None, Start((TASK,), ()), Start((TASK,), ())),
        ((TASK,), OPEN, Add(OPEN, (TASK,)), Close(OPEN, (TASK,), (), METADATA)),
    ):
        state = StreamState(held=held, message=message)
        assert _step_to_write(state, 1_000) == written
        assert _step_to_finish(state, METADATA) == finished


def test_the_note_goes_in_the_open_message_or_else_in_a_post():
    for held, is_lost in product(HELD, (False, True)):
        state = StreamState(held=held, is_lost=is_lost)
        assert _step_to_tell(state, NOTE) == (Find() if is_lost else Post(NOTE))
        told = _step_to_tell(replace(state, message=OPEN), NOTE)
        assert isinstance(told, Close)
        assert (told.message, told.rest, told.metadata) == (OPEN, (), None)
        assert text_of(told.chunks) == text_of(held) + note_after_reply(NOTE)
        assert told.chunks.count(TASK) == held.count(TASK)


# --- what an answer changes -----------------------------------------------------


def test_what_came_of_a_call_is_read_from_its_error():
    expected = {
        "msg_too_long": Outcome.FULL,
        "message_not_in_streaming_state": Outcome.CLOSED,
        "ratelimited": Outcome.REFUSED,
        "channel_not_found": Outcome.REFUSED,
        "internal_error": Outcome.UNANSWERED,
        "fatal_error": Outcome.UNANSWERED,
    }
    for reason, outcome in expected.items():
        assert read_outcome(_error({"ok": False, "error": reason})) is outcome
    for error in (
        NoTimestampError(),
        aiohttp.ServerDisconnectedError(),
        TimeoutError(),
        SlackApiError("A gateway's page", _error({}).response),
    ):
        assert read_outcome(error) is Outcome.UNANSWERED
    for error in (SlackRequestError("not sent"), ValueError()):
        assert read_outcome(error) is Outcome.REFUSED


HELLO = (markdown("Hello"),)
REST = (markdown("Rest"),)


def test_a_message_that_was_not_opened_is_known_or_looked_for():
    state = StreamState(held=(markdown("HelloRest"),), opening="```\n")
    step = Start(HELLO, REST)
    for outcome, message, held, is_lost in (
        (Outcome.TAKEN, Message("2.0", "Hello"), REST, False),
        (Outcome.REFUSED, None, state.held, False),
        # What it was to open with may be there, so it is not sent again.
        (Outcome.UNANSWERED, None, REST, True),
    ):
        then = _after_start(state, step, outcome, "2.0")
        assert then == after(state, step, outcome, ts="2.0")
        assert (then.message, then.held, then.is_lost) == (message, held, is_lost)
        assert then.failed == (outcome is not Outcome.TAKEN)


def test_what_a_message_did_not_take_goes_on_after_it():
    state = StreamState(held=HELLO, message=OPEN)
    grown = replace(OPEN, text="Before. Hello")
    for outcome, message, held, failed in (
        (Outcome.TAKEN, grown, (), False),
        (Outcome.FULL, replace(OPEN, is_full=True), HELLO, False),
        (Outcome.CLOSED, None, HELLO, False),
        (Outcome.REFUSED, OPEN, HELLO, True),
        # It may be there already.
        (Outcome.UNANSWERED, OPEN, (), True),
    ):
        then = _after_add(state, Add(OPEN, HELLO), outcome)
        assert then == after(state, Add(OPEN, HELLO), outcome)
        assert (then.message, then.held, then.failed) == (message, held, failed)


def test_a_message_looked_for_is_found_or_let_go():
    state = StreamState(Telling(NOTE), is_lost=True)
    for outcome in (Outcome.TAKEN, Outcome.REFUSED, Outcome.UNANSWERED):
        assert after(state, Find(), outcome) == replace(state, is_lost=False)
    found = after(state, Find(), Outcome.TAKEN, ts="2.0")
    assert found == replace(state, is_lost=False, message=Message("2.0"))


def test_a_note_is_posted_once_whatever_comes_of_it():
    for outcome in Outcome:
        then = after(StreamState(Telling(NOTE)), Post(NOTE), outcome)
        assert (then.goal, then.failed) == (Told(), outcome is not Outcome.TAKEN)


def test_a_close_that_slack_answers_leaves_the_message():
    # The message, how it was answered, and what of Hello and Rest is still to go.
    for message, outcome, left in (
        (OPEN, Outcome.TAKEN, REST),
        # Slack closed it itself, without this.
        (OPEN, Outcome.CLOSED, (markdown("HelloRest"),)),
        # An earlier close, which got no answer, went through with it.
        (replace(OPEN, doubt=Doubt.CLOSED), Outcome.CLOSED, REST),
        (replace(OPEN, doubt=Doubt.WHOLE), Outcome.CLOSED, REST),
    ):
        state = StreamState(held=(markdown("HelloRest"),), message=message)
        step = Close(message, HELLO, REST, None)
        then = _after_close(state, step, outcome)
        assert then == after(state, step, outcome)
        assert (then.message, then.held, then.failed) == (None, left, False)


def test_a_close_that_failed_leaves_the_message_to_be_closed_again():
    state = StreamState(Finishing(METADATA), HELLO, OPEN)
    step = Close(OPEN, HELLO, (), METADATA)
    for outcome, doubt in (
        (Outcome.REFUSED, Doubt.NONE),
        (Outcome.UNANSWERED, Doubt.WHOLE),
    ):
        again = replace(OPEN, closes=1, doubt=doubt)
        assert _after_close(state, step, outcome) == replace(state, message=again)


def test_a_close_that_is_too_long_is_made_with_nothing():
    # It is open, then, whatever an earlier close without an answer left in doubt.
    for goal, doubt in product((Finishing(METADATA), Telling(NOTE)), Doubt):
        message = replace(OPEN, doubt=doubt)
        state = StreamState(goal, HELLO, message)
        full = _after_close(state, Close(message, HELLO, (), None), Outcome.FULL)
        assert full == replace(state, message=replace(OPEN, is_full=True))


def test_the_note_is_told_once_a_message_closed_with_it():
    ending = (markdown("Hello" + note_after_reply(NOTE)),)
    state = StreamState(Telling(NOTE), HELLO, OPEN)
    assert _closed_with(state, Close(OPEN, ending, (), None)).goal == Told()
    # A full one closes without it.
    full = replace(OPEN, is_full=True)
    assert _closed_with(state, Close(full, (), HELLO, None)) == replace(
        state, message=None
    )
    for goal in (Writing(), Finishing(METADATA)):
        closed = _closed_with(replace(state, goal=goal), Close(OPEN, HELLO, REST, None))
        assert (closed.goal, closed.held) == (goal, REST)


def test_a_reply_found_whole_and_closed_gets_no_note():
    for doubt, goal in ((Doubt.CLOSED, Telling(NOTE)), (Doubt.WHOLE, Told())):
        message = replace(OPEN, doubt=doubt, is_full=True)
        state = StreamState(Telling(NOTE), HELLO, message)
        step = Close(message, (), HELLO, None)
        then = _after_close(state, step, Outcome.CLOSED)
        assert then == replace(state, message=None, goal=goal)


def test_a_close_that_fails_is_tried_three_times_in_all():
    for goal, outcome in product(
        GOALS[:3], (Outcome.FULL, Outcome.REFUSED, Outcome.UNANSWERED)
    ):
        full = replace(OPEN, is_full=True)
        state = StreamState(goal, HELLO, full)
        for tried in range(1, MAX_CLOSES):
            assert state.message is not None
            step = Close(state.message, (), HELLO, None)
            state = _after_failed_close(state, step, outcome)
            assert state.message is not None
            assert (state.message.closes, state.failed) == (tried, False)
        step = Close(state.message, (), HELLO, None)
        state = _after_failed_close(state, step, outcome)
        assert state.held == HELLO
        if isinstance(goal, Telling):
            # The message is left, and the note goes in a post.
            assert (state.message, state.goal) == (None, goal)
        else:
            assert state.failed
            assert state.message is not None
            assert state.message.closes == 0


def test_what_a_failed_close_may_have_brought_is_not_sent_again():
    last_try = replace(OPEN, closes=MAX_CLOSES - 1)
    held = (markdown("HelloRest"),)
    for outcome, rest, left in (
        (Outcome.REFUSED, REST, held),
        (Outcome.UNANSWERED, REST, REST),
        (Outcome.UNANSWERED, (), ()),
    ):
        state = StreamState(held=held, message=last_try)
        then = _after_failed_close(state, Close(last_try, HELLO, rest, None), outcome)
        assert (then.held, then.failed) == (left, True)
        # What is left goes in the next message, so this one takes no more.
        assert then.message is not None
        assert then.message.is_full == (outcome is Outcome.UNANSWERED and bool(rest))


def test_a_close_without_an_answer_leaves_a_doubt():
    ends = Close(OPEN, HELLO, (), METADATA)
    goes_on = Close(OPEN, HELLO, REST, None)
    full = Close(replace(OPEN, is_full=True), (), HELLO, None)
    for goal, step, doubt in (
        # Only what the reply was to end with makes it whole.
        (Finishing(METADATA), ends, Doubt.WHOLE),
        (Finishing(METADATA), goes_on, Doubt.CLOSED),
        (Finishing(METADATA), full, Doubt.CLOSED),
        (Writing(), goes_on, Doubt.CLOSED),
        (Telling(NOTE), ends, Doubt.CLOSED),
    ):
        state = StreamState(goal, message=step.message)
        assert _doubt_after(state, step, Outcome.UNANSWERED) is doubt
        assert _doubt_after(state, step, Outcome.REFUSED) is Doubt.NONE
        for before in Doubt:
            again = replace(step, message=replace(step.message, doubt=before))
            assert _doubt_after(state, again, Outcome.REFUSED) is before
            # Whole only while every such close had the last of the reply.
            assert _doubt_after(state, again, Outcome.UNANSWERED) is (
                Doubt.CLOSED if before is Doubt.CLOSED else doubt
            )


# --- the parts the steps are made of -------------------------------------------

CHUNKS: list[tuple[dict, ...]] = [*HELD, (TASK, markdown("Bye")), (TASK, TASK)]


def test_markdown_is_one_chunk_or_none():
    assert _markdown("") == ()
    assert _markdown("a\n") == (markdown("a\n"),)


def test_the_text_of_chunks_is_their_markdown_in_order():
    for chunks, text in (
        ((), ""),
        ((TASK,), ""),
        ((markdown("a"),), "a"),
        ((TASK, markdown("a"), TASK, markdown("b\n")), "ab\n"),
    ):
        assert _text_of(chunks) == text


def test_joining_keeps_everything_in_order_and_makes_markdown_that_meets_one():
    for one, other in product(CHUNKS, repeat=2):
        joined = _joined(one, other)
        assert text_of(joined) == text_of(one) + text_of(other)
        assert joined.count(TASK) == one.count(TASK) + other.count(TASK)
        meets = bool(one and other) and TASK not in (one[-1], other[0])
        assert len(joined) == len(one) + len(other) - meets


def test_a_task_update_is_sent_at_once_and_markdown_when_there_is_enough():
    hello = markdown("Hello")
    for held, buffer_size, due in (
        ((hello,), 4, True),
        ((hello,), 5, True),
        ((hello,), 6, False),
        ((TASK,), 1_000, True),
        ((hello, TASK), 1_000, True),
        ((TASK, hello), 1_000, True),
    ):
        assert _is_due(held, buffer_size) == due, (held, buffer_size)


def test_a_new_message_opens_with_the_code_block_that_goes_on():
    for opening, chunks in product(("", "```py\n"), CHUNKS):
        start = _start(StreamState(opening=opening), chunks, (TASK,))
        assert text_of(start.chunks) == opening + text_of(chunks)
        assert start.chunks.count(TASK) == chunks.count(TASK)
        assert start.rest == (TASK,)


def test_what_is_held_is_parted_at_a_break_and_nothing_is_lost():
    pieces = (markdown("Short."), markdown(PARAGRAPH + "More."), TASK)
    for count in range(4):
        for held in product(pieces, repeat=count):
            now, rest = _until_break(StreamState(held=held))
            assert text_of(now) + text_of(rest) == text_of(held)
            assert (*now, *rest).count(TASK) == held.count(TASK)
            assert bool(rest) == (held[:1] == (pieces[1],))
            if rest:
                assert now == (markdown(PARAGRAPH),)
    # What the message has already counts, and so does a code block it is in.
    for text, more, at in (
        (PARAGRAPH[:-2], "\n\nMore.", 2),
        (PARAGRAPH + "So. ", "More.\n\nRest.", 7),
        ("word " * 10, "More.\n\nRest.", None),
        (CODE, "more\nrest\n", 0),
        (CODE[:-1], "more\nrest\n", 5),
    ):
        state = StreamState(message=Message("1.0", text), held=(markdown(more),))
        now, rest = _until_break(state)
        assert (text_of(now), text_of(rest)) == (
            more[:at],
            more[at:] if at is not None else "",
        )


def test_a_reply_that_stops_holds_its_markdown_but_no_task_update():
    for state, held in product(STATES, CHUNKS):
        then = _failed(state, held)
        assert (text_of(then.held), then.held.count(TASK)) == (text_of(held), 0)
        assert then == replace(state, held=then.held, failed=True)


def test_leaving_a_message_forgets_it_but_for_an_open_code_block():
    for text, opening in (
        ("text", ""),
        ("```py\ncode", "```py\n"),
        ("```\na\n```\n", ""),
    ):
        for state in STATES:
            assert _moved_on(state, text) == replace(
                state, message=None, opening=opening
            )


def test_the_newest_message_streaming_that_no_stream_holds_is_found():
    for count in range(5):
        for states in product((None, "completed", "in_progress"), repeat=count):
            messages = [
                {"ts": f"{n}.0", **({"streaming_state": state} if state else {})}
                for n, state in enumerate(states)
            ]
            # One that does not say its time cannot be told apart.
            odd: list[dict] = [
                {"streaming_state": "in_progress"},
                {"streaming_state": "in_progress", "ts": 9.0},
            ]
            for held_by in product((False, True), repeat=count):
                held = [
                    StreamState(message=Message(f"{n}.0"))
                    for n, holds in enumerate(held_by)
                    if holds
                ] + [StreamState()]
                candidates = [
                    n
                    for n in range(count)
                    if states[n] == "in_progress" and not held_by[n]
                ]

                for given in (messages, [*messages, *odd]):
                    assert unheld_streaming_message(given, held) == (
                        f"{max(candidates)}.0" if candidates else None
                    ), (states, held)


# What is no Markdown to read, however like it.
ODD_CHUNKS: list[dict] = [
    {},
    {"type": "markdown_text"},
    {"text": "a"},
    *({"type": "markdown_text", "text": odd} for odd in (None, 1, ["a"], {"a": 1})),
    *({"type": odd, "text": "a"} for odd in (None, 1, ["markdown_text"], {}, "x")),
]


def test_a_chunk_is_markdown_only_when_it_says_so_and_holds_text():
    for text in ("", "a", "二行\n目"):
        assert _markdown_in({"type": "markdown_text", "text": text}) == text
    for odd in [TASK, *ODD_CHUNKS]:
        assert _markdown_in(odd) is None


def test_an_odd_chunk_goes_to_slack_as_it_came():
    for state, odd in product(STATES, ODD_CHUNKS):
        more = with_more(state, markdown_text="a", chunks=[odd])
        assert more.held[-1] == odd
        assert text_of(more.held[:-1]) == text_of(state.held) + "a"
    for odd, message in product(ODD_CHUNKS, (None, Message("1.0"))):
        held = (*_markdown("a"), odd, *_markdown("b"))
        # It is sent right away, however little there is.
        for goal in (Writing(), Finishing(None), Telling("n")):
            step = next_step(StreamState(goal=goal, held=held, message=message), 1000)
            if message is None and isinstance(goal, Telling):
                # Nothing was shown yet, so the note is all that is.
                assert step == Post("n")
                continue
            assert isinstance(step, (Start, Add, Close))
            rest = () if isinstance(step, Add) else step.rest
            assert (*step.chunks, *rest).count(odd) == 1


def test_what_is_none_of_the_kinds_there_are_ends_the_reply_as_failed():
    for state, unknown in product(STATES, (None, "x", 1, {})):
        odd = cast("Never", unknown)
        assert _step_to_nowhere(odd) is None
        for then in (
            _after_unknown(state, odd),
            after(state, odd, Outcome.TAKEN),
            _after_add(state, Add(OPEN, HELLO), odd),
        ):
            assert then.failed
            assert then.held == ()
            assert next_step(then, BUFFER) is None
        full = state.message is not None and state.message.is_full
        if not (state.failed or full):
            assert next_step(replace(state, goal=odd), BUFFER) is None
