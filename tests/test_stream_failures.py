"""What each step of a streamed reply leaves when a Slack call fails.

The thread is the fake of `test_reply_failures`. Each test is of one method of
`RotatingChatStream`, from where the reply has come to when it is called.

What a step sends arrives whole or, when the step raises, up to some point:
nothing is lost, repeated or put out of order without the caller being told.
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Awaitable, Callable

import pytest
from footfault import Patch, Result, check, run
from slack_sdk.errors import SlackApiError
from test_reply_failures import (
    ANY_CALL,
    CHANNEL,
    CODE,
    FULL,
    THREAD,
    FakeSlack,
    is_unanswered,
    patches,
    slack_error,
)

from cobito import RotatingChatStream
from cobito._stream_logic import Message, PendingAppend
from cobito._stream_service import _open_streams

PARAGRAPH = "word " * 1200 + "\n\n"


def stream(slack: FakeSlack, buffer_size: int = 1) -> RotatingChatStream:
    return RotatingChatStream(
        slack,
        channel=CHANNEL,
        thread_ts=THREAD,
        recipient_team_id="T0AAA0001",
        recipient_user_id=None,
        buffer_size=buffer_size,
    )


def is_one_over(slack: FakeSlack, result: Result) -> bool:
    """Whether all that failed is one message being full or closed by Slack."""
    effects = [failure.effect for failure in result.failures()]
    return effects in ([FULL.effect], [slack.close_itself])


# What is in the thread before the step, what the step adds, how much the SDK
# holds back, and how many messages the reply then takes.
STEPS = [
    (None, "Hello", 1, 1),
    ("Hello", " world.", 1, 1),
    # The SDK holds appends until enough text has gathered.
    ("Hel", "lo, world.", 8, 1),
    # Past SOFT_MESSAGE_LENGTH the reply moves on to a second message.
    (PARAGRAPH, PARAGRAPH + "tail.", 1, 2),
]
# The same of what an append does once the reply is open. Only `_append` looks
# for where to move on.
APPENDS = [
    *((RotatingChatStream.append, *step) for step in STEPS),
    *((RotatingChatStream._append, *step) for step in STEPS[1:]),
    *((RotatingChatStream._append_or_rotate, *step) for step in STEPS[1:3]),
]


@pytest.mark.parametrize(
    ("append", "before", "added", "buffer_size", "messages"), APPENDS
)
def test_an_append_arrives_whole_or_raises_with_what_arrived_in_order(
    append: Callable[..., Awaitable[None]],
    before: str | None,
    added: str,
    buffer_size: int,
    messages: int,
):
    slack = FakeSlack()
    streamer = stream(slack, buffer_size)

    async def underway() -> list[object]:
        if before:
            await streamer.append(markdown_text=before)
        return [streamer]

    runs = run(
        append,
        args=underway,
        kwargs={"markdown_text": added, "chunks": None},
        patches=patches(slack),
        reset=[slack, streamer, _open_streams.clear],
    )
    next(runs)
    whole = (before or "") + added
    assert slack.text() == whole
    assert len(slack.streams) == messages
    assert len(_open_streams) == 1

    def it_arrives_whole_unless_it_raises(result: Result) -> None:
        raised = result.raised is not None
        assert slack.text() == whole or (raised and whole.startswith(slack.text()))

    # The reply goes on in a new message instead.
    def one_message_that_is_over_does_not_fail_it(result: Result) -> None:
        assert not is_one_over(slack, result) or result.raised is None

    # So that a shutdown closes it.
    def the_reply_is_on_the_list_of_those_open(result: Result) -> None:
        assert len(_open_streams) == 1

    check(
        runs,
        it_arrives_whole_unless_it_raises,
        one_message_that_is_over_does_not_fail_it,
        the_reply_is_on_the_list_of_those_open,
    )


@pytest.mark.parametrize(("before", "added", "buffer_size", "messages"), STEPS[:3])
def test_a_stop_closes_the_reply_whole_or_raises(
    before: str | None, added: str, buffer_size: int, messages: int
):
    slack = FakeSlack()
    streamer = stream(slack, buffer_size)

    async def underway() -> list[object]:
        if before:
            await streamer.append(markdown_text=before)
        return []

    runs = run(
        streamer.stop,
        args=underway,
        kwargs={"markdown_text": added},
        patches=patches(slack),
        reset=[slack, streamer, _open_streams.clear],
    )
    next(runs)
    whole = (before or "") + added
    assert slack.text() == whole
    assert len(slack.streams) == messages
    assert not slack.open

    def it_is_closed_whole_unless_it_raises(result: Result) -> None:
        raised = result.raised is not None
        closed_whole = (slack.text(), slack.open) == (whole, set())
        assert closed_whole or (raised and whole.startswith(slack.text()))

    # The reply goes on in a new message instead.
    def one_message_that_is_over_does_not_fail_it(result: Result) -> None:
        assert not is_one_over(slack, result) or result.raised is None

    # The caller is closing it, so a shutdown does not.
    def the_reply_is_off_the_list_of_those_open(result: Result) -> None:
        assert not _open_streams

    check(
        runs,
        one_message_that_is_over_does_not_fail_it,
        it_is_closed_whole_unless_it_raises,
        the_reply_is_off_the_list_of_those_open,
    )


def is_noted(streamer: RotatingChatStream, result: Result, *, closing: bool) -> bool:
    """Whether the reply knows what the call that failed may have done."""
    lost = is_unanswered(result.raised)
    gone = "not_in_streaming_state" in str(result.raised)
    known = streamer._state.message
    if gone or (lost and closing and streamer.ts is not None):
        return known is Message.MAYBE_CLOSED
    if streamer.ts is not None:
        return known is Message.OPENED
    return known is (Message.MAYBE_OPENED if lost else Message.NOT_OPENED)


@pytest.mark.parametrize(("before", "added", "buffer_size", "messages"), STEPS[1:3])
def test_what_is_handed_to_a_message_is_kept_until_it_lands(
    before: str, added: str, buffer_size: int, messages: int
):
    slack = FakeSlack()
    streamer = stream(slack, buffer_size)
    append = PendingAppend(added, None)

    async def underway() -> list[object]:
        await streamer.append(markdown_text=before)
        return [append]

    runs = run(
        streamer._append_to_streamer,
        args=underway,
        patches=patches(slack),
        reset=[slack, streamer, _open_streams.clear],
    )
    next(runs)
    assert slack.text() == before + added
    assert not streamer._state.pending

    def it_raises_and_keeps_what_may_not_have_landed(result: Result) -> None:
        assert result.raised is not None
        assert streamer._state.pending[-1] is append
        assert (before + added).startswith(slack.text())

    def it_is_noted_what_the_call_may_have_done(result: Result) -> None:
        assert is_noted(streamer, result, closing=False)

    check(
        runs,
        it_raises_and_keeps_what_may_not_have_landed,
        it_is_noted_what_the_call_may_have_done,
    )


@pytest.mark.parametrize(("before", "added", "buffer_size", "messages"), STEPS[1:3])
def test_a_close_leaves_nothing_pending_or_raises(
    before: str, added: str, buffer_size: int, messages: int
):
    slack = FakeSlack()
    streamer = stream(slack, buffer_size)

    async def underway() -> list[object]:
        await streamer.append(markdown_text=before)
        return []

    runs = run(
        streamer._close,
        args=underway,
        kwargs={"markdown_text": added},
        patches=patches(slack),
        reset=[slack, streamer, _open_streams.clear],
    )
    next(runs)
    assert (slack.text(), slack.open) == (before + added, set())
    assert not streamer._state.pending

    def it_raises_and_keeps_what_was_pending(result: Result) -> None:
        assert result.raised is not None
        pending = [each.markdown_text for each in streamer._state.pending]
        # The SDK holds the first part only where it is short of the buffer.
        assert pending == ([before] if len(before) < buffer_size else [])
        [failure] = result.failures()
        if failure.effect == slack.stop_unanswered:
            assert slack.text() == before + added
        else:
            assert slack.text() == ("" if pending else before)

    def it_is_noted_what_the_call_may_have_done(result: Result) -> None:
        assert is_noted(streamer, result, closing=True)

    check(
        runs,
        it_raises_and_keeps_what_was_pending,
        it_is_noted_what_the_call_may_have_done,
    )


# What Slack has of a message that is left for a new one, and what is still
# pending then. Leaving a code block opens it again in the new message.
LEFT = [("Hello wo", "rld."), (CODE, "more\n"), ("Hello", " world.")]
FENCE = "```\n"


def moves_on(
    slack: FakeSlack, streamer: RotatingChatStream, whole: str
) -> list[Callable[[Result], None]]:
    """What holds of a reply that moves on to a new message, whatever fails."""

    def written() -> str:
        return slack.text().replace(FENCE, "")

    def nothing_is_lost_or_repeated_unless_it_raises(result: Result) -> None:
        pending = "".join(each.markdown_text or "" for each in streamer._state.pending)
        if result.raised is None:
            assert written() + pending.replace(FENCE, "") == whole.replace(FENCE, "")
        else:
            assert whole.replace(FENCE, "").startswith(written())

    def the_message_it_left_is_closed_unless_it_raises(result: Result) -> None:
        assert result.raised is not None or slack.open <= {streamer.ts}

    return [
        nothing_is_lost_or_repeated_unless_it_raises,
        the_message_it_left_is_closed_unless_it_raises,
    ]


@pytest.mark.parametrize(("sent", "held"), LEFT)
def test_a_full_message_is_left_for_one_that_takes_what_was_pending(
    sent: str, held: str
):
    slack = FakeSlack()
    streamer = stream(slack, 8 if len(sent) >= 8 else 5)

    async def underway() -> list[object]:
        await streamer.append(markdown_text=sent)
        # A message that is full refuses it, and it stays pending.
        with pytest.MonkeyPatch.context() as patched:
            patched.setattr(slack, "chat_appendStream", refusing)
            with contextlib.suppress(SlackApiError):
                await streamer._append_to_streamer(PendingAppend(held, None))
        return []

    async def refusing(**_: object) -> None:
        raise slack_error("msg_too_long")

    checks = moves_on(slack, streamer, sent + held)
    runs = run(
        streamer._rotate,
        args=underway,
        patches=patches(slack),
        reset=[slack, streamer, _open_streams.clear],
    )
    happy = next(runs)
    for each in checks:
        each(happy)
    [left, *_] = slack.streams
    assert slack.streams[left] == sent

    # Closed again, it is closed for sure.
    def one_close_with_no_answer_does_not_fail_it(result: Result) -> None:
        failed = result.failed_calls()
        lost = [
            is_unanswered(call.failure.effect)
            for call in failed
            if call.failure and call.function == slack.chat_stopStream
        ]
        assert lost != [True] or len(failed) > 1 or result.raised is None

    check(runs, *checks, one_close_with_no_answer_does_not_fail_it)


@pytest.mark.parametrize(("sent", "held"), LEFT[:2])
def test_a_message_ends_at_a_break_with_all_of_it_and_a_new_one_follows(
    sent: str, held: str
):
    slack = FakeSlack()
    streamer = stream(slack, 8)

    async def underway() -> list[object]:
        await streamer.append(markdown_text=sent)
        # The SDK holds it back, and it goes with the close.
        await streamer.append(markdown_text=held)
        return []

    checks = moves_on(slack, streamer, sent + held)
    runs = run(
        streamer._move_on,
        args=underway,
        kwargs={"fence": "```" if sent == CODE else None},
        patches=patches(slack),
        reset=[slack, streamer, _open_streams.clear],
    )
    happy = next(runs)
    for each in checks:
        each(happy)
    assert slack.streams == {next(iter(slack.streams)): sent + held}
    opening = "".join(each.markdown_text or "" for each in streamer._state.pending)
    assert opening == (FENCE if sent == CODE else "")

    # What was pending goes on in the new message instead.
    def one_message_that_is_over_does_not_fail_it(result: Result) -> None:
        assert not is_one_over(slack, result) or result.raised is None

    check(runs, *checks, one_message_that_is_over_does_not_fail_it)


def test_an_upload_gives_the_file_or_raises():
    slack = FakeSlack()
    runs = run(
        stream(slack).upload_file,
        kwargs={"name": "report.txt", "data": b"data"},
        patches=[Patch(slack.files_upload_v2, failures=ANY_CALL)],
        reset=[slack],
    )
    next(runs)
    assert slack.files == ["report.txt"]

    def a_file_slack_did_not_take_raises_why(result: Result) -> None:
        assert [result.raised] == [f.effect for f in result.failures()]
        assert not slack.files

    check(runs, a_file_slack_did_not_take_raises_why)


def test_an_empty_file_is_left_out():
    # Slack refuses one, and the reply goes on without it.
    slack = FakeSlack()
    asyncio.run(stream(slack).upload_file(name="empty.txt", data=b""))
    assert not slack.files


def test_closing_an_unfinished_reply_adds_only_the_note_or_raises():
    slack = FakeSlack()
    streamer = stream(slack, 3)

    async def underway() -> list[object]:
        # The SDK holds "lo" back, and it goes with the reply.
        await streamer.append(markdown_text="Hel")
        await streamer.append(markdown_text="lo")
        return []

    runs = run(
        streamer.close_unfinished,
        args=underway,
        kwargs={"markdown_text": " (stopped)"},
        patches=[Patch(slack.chat_stopStream, failures=ANY_CALL)],
        reset=[slack, streamer, _open_streams.clear],
    )
    next(runs)
    assert not slack.open
    assert slack.text() == "Hel (stopped)"

    def it_raises_and_leaves_the_message_as_it_was(result: Result) -> None:
        assert [result.raised] == [f.effect for f in result.failures()]
        assert slack.text() == "Hel"

    check(runs, it_raises_and_leaves_the_message_as_it_was)
