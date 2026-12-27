"""What each step of a streamed reply leaves when a Slack call fails.

The thread is the fake of `test_reply_failures`. Each test is of one method of
`RotatingChatStream`, from where the reply has come to when it is called.

What a step sends arrives whole or, when the step raises, up to some point:
nothing is lost, repeated or put out of order without the caller being told.
"""

from __future__ import annotations

import asyncio

import pytest
from footfault import Patch, Result, check, run
from test_reply_failures import (
    ANY_CALL,
    CHANNEL,
    FULL,
    THREAD,
    FakeSlack,
    patches,
)

from cobito import RotatingChatStream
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


@pytest.mark.parametrize(("before", "added", "buffer_size", "messages"), STEPS)
def test_an_append_arrives_whole_or_raises_with_what_arrived_in_order(
    before: str | None, added: str, buffer_size: int, messages: int
):
    slack = FakeSlack()
    streamer = stream(slack, buffer_size)

    async def underway() -> list[object]:
        if before:
            await streamer.append(markdown_text=before)
        return []

    runs = run(
        streamer.append,
        args=underway,
        kwargs={"markdown_text": added},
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
    def one_full_message_does_not_fail_it(result: Result) -> None:
        full = [failure.effect for failure in result.failures()] == [FULL.effect]
        assert not full or result.raised is None

    # So that a shutdown closes it.
    def the_reply_is_on_the_list_of_those_open(result: Result) -> None:
        assert len(_open_streams) == 1

    check(
        runs,
        it_arrives_whole_unless_it_raises,
        one_full_message_does_not_fail_it,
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
    def one_full_message_does_not_fail_it(result: Result) -> None:
        full = [failure.effect for failure in result.failures()] == [FULL.effect]
        assert not full or result.raised is None

    # The caller is closing it, so a shutdown does not.
    def the_reply_is_off_the_list_of_those_open(result: Result) -> None:
        assert not _open_streams

    check(
        runs,
        one_full_message_does_not_fail_it,
        it_is_closed_whole_unless_it_raises,
        the_reply_is_off_the_list_of_those_open,
    )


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
