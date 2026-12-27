"""What each step of a streamed reply leaves when a Slack call fails.

The thread is the fake of `test_reply_failures`. Each test is of one method of
`RotatingChatStream`: the reply is brought to where that method takes over,
and only the calls the method makes then fail.

What a step sends arrives whole or, when the step raises, up to some point:
nothing is lost, repeated or put out of order without the caller being told.
"""

from __future__ import annotations

import aiohttp
import pytest
from footfault import Patch, Result, check, run
from slack_sdk.errors import SlackApiError
from test_reply_failures import (
    ANY_CALL,
    CHANNEL,
    FULL,
    THREAD,
    FakeSlack,
    failing_when,
    patches,
)

from cobito import RotatingChatStream
from cobito._stream import _open_streams

PARAGRAPH = "word " * 1200 + "\n\n"


class StepSlack(FakeSlack):
    """The thread, told when the step under test begins."""

    begun = False


def stream(slack: FakeSlack, buffer_size: int = 1) -> RotatingChatStream:
    return RotatingChatStream(
        slack,
        channel=CHANNEL,
        thread_ts=THREAD,
        recipient_team_id="T0AAA0001",
        recipient_user_id=None,
        buffer_size=buffer_size,
    )


def step_patches(slack: StepSlack) -> list[Patch]:
    return [failing_when(lambda **_: slack.begun, patch) for patch in patches(slack)]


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
    slack = StepSlack()

    async def append() -> Exception | None:
        streamer = stream(slack, buffer_size)
        if before:
            await streamer.append(markdown_text=before)
        slack.begun = True
        try:
            await streamer.append(markdown_text=added)
        except (SlackApiError, aiohttp.ClientError, TimeoutError) as error:
            return error
        return None

    runs = run(append, step_patches(slack), reset=[slack, _open_streams.clear])
    assert next(runs).return_value is None
    whole = (before or "") + added
    assert slack.text() == whole
    assert len(slack.streams) == messages
    assert len(_open_streams) == 1

    def it_arrives_whole_unless_it_raises(result: Result) -> None:
        raised = result.return_value is not None
        assert slack.text() == whole or (raised and whole.startswith(slack.text()))

    # The reply goes on in a new message instead.
    def one_full_message_does_not_fail_it(result: Result) -> None:
        full = [failure.effect for failure in result.failures()] == [FULL.effect]
        assert not full or result.return_value is None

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
    slack = StepSlack()

    async def stop() -> Exception | None:
        streamer = stream(slack, buffer_size)
        if before:
            await streamer.append(markdown_text=before)
        slack.begun = True
        try:
            await streamer.stop(markdown_text=added)
        except (SlackApiError, aiohttp.ClientError, TimeoutError) as error:
            return error
        return None

    runs = run(stop, step_patches(slack), reset=[slack, _open_streams.clear])
    assert next(runs).return_value is None
    whole = (before or "") + added
    assert slack.text() == whole
    assert len(slack.streams) == messages
    assert not slack.open

    def it_is_closed_whole_unless_it_raises(result: Result) -> None:
        raised = result.return_value is not None
        closed_whole = (slack.text(), slack.open) == (whole, set())
        assert closed_whole or (raised and whole.startswith(slack.text()))

    # The reply goes on in a new message instead.
    def one_full_message_does_not_fail_it(result: Result) -> None:
        full = [failure.effect for failure in result.failures()] == [FULL.effect]
        assert not full or result.return_value is None

    # The caller is closing it, so a shutdown does not.
    def the_reply_is_off_the_list_of_those_open(result: Result) -> None:
        assert not _open_streams

    check(
        runs,
        one_full_message_does_not_fail_it,
        it_is_closed_whole_unless_it_raises,
        the_reply_is_off_the_list_of_those_open,
    )


def test_an_upload_gives_the_file_or_raises_and_skips_an_empty_one():
    slack = FakeSlack()
    files = {"report.txt": b"data", "empty.txt": b"", "chart.png": b"png"}

    async def upload() -> Exception | None:
        streamer = stream(slack)
        for name, data in files.items():
            try:
                await streamer.upload_file(name=name, data=data)
            except (SlackApiError, aiohttp.ClientError, TimeoutError) as error:
                return error
        return None

    runs = run(upload, [Patch(slack.files_upload_v2, failures=ANY_CALL)], reset=[slack])
    # Slack refuses an empty file, so the reply goes on without it.
    assert next(runs).return_value is None
    assert slack.files == ["report.txt", "chart.png"]

    def a_file_slack_did_not_take_raises_why(result: Result) -> None:
        assert result.return_value is not None
        tried = [call.kwargs["filename"] for call in result.calls()]
        assert slack.files == tried[:-1]

    check(runs, a_file_slack_did_not_take_raises_why)


def test_closing_an_unfinished_reply_adds_only_the_note_or_raises():
    slack = StepSlack()

    async def close() -> Exception | None:
        # The SDK holds "lo" back, and it goes with the reply.
        streamer = stream(slack, 3)
        await streamer.append(markdown_text="Hel")
        await streamer.append(markdown_text="lo")
        slack.begun = True
        try:
            await streamer.close_unfinished(markdown_text=" (stopped)")
        except (SlackApiError, aiohttp.ClientError, TimeoutError) as error:
            return error
        return None

    runs = run(close, step_patches(slack), reset=[slack, _open_streams.clear])
    assert next(runs).return_value is None
    assert not slack.open
    assert slack.text() == "Hel (stopped)"

    def it_raises_and_leaves_the_message_as_it_was(result: Result) -> None:
        assert result.return_value is not None
        assert slack.text() == "Hel"

    check(runs, it_raises_and_leaves_the_message_as_it_was)
