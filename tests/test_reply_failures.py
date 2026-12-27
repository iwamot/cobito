"""What a reply leaves in its thread when a Slack call fails.

A reply here is run the way an app runs one: the waiting reaction goes on,
the agent's events are rendered by `ReplyRenderer` into a
`RotatingChatStream`, and a failure is reported with `report_reply_failure`
before the reaction comes off. Slack is a fake that keeps the thread's
state, and each run fails one of its calls, at every position and in every
way that call can fail, and, once more, each call made after that failure,
such as the post of the failure note. Appending to or closing a message can
also find that Slack has closed it itself.

Whatever fails, no streamed message may be left open unless Slack refused
to close it twice, the reaction that went on must come off unless taking it
off is what failed, no file may arrive twice, and the thread must end with
either the whole reply or the part that arrived followed by one failure
note. The reply raises only when the note itself could not be posted, and
then the thread holds the part that arrived. The reaction is only a marker,
so a failure to put it on or take it off leaves the reply whole, and so
does one `msg_too_long`: the reply rolls over to a new message.
"""

import logging
from collections.abc import Callable

import aiohttp
import pytest
from footfault import Failure, Patch, Result, check, run
from slack_sdk.errors import SlackApiError
from slack_sdk.web.async_client import AsyncWebClient
from slack_sdk.web.async_slack_response import AsyncSlackResponse

from cobito import (
    FileOutput,
    ReplyEvent,
    ReplyRenderer,
    RotatingChatStream,
    TextDelta,
    ToolResult,
    ToolUse,
    WaitingReaction,
    report_reply_failure,
)
from cobito._stream import _open_streams
from cobito._stream_logic import note_after_reply
from cobito._texts import REPLY_FAILURE_TEXT

logger = logging.getLogger(__name__)

CHANNEL = "C0AAA0001"
THREAD = "1700000000.000100"


def response(data: dict[str, object]) -> AsyncSlackResponse:
    return AsyncSlackResponse(
        client=None,
        http_verb="POST",
        api_url="https://slack.com/api/",
        req_args={},
        data=data,
        headers={},
        status_code=200,
    )


def slack_error(reason: str) -> SlackApiError:
    return SlackApiError(reason, response({"ok": False, "error": reason}))


class FakeSlack(AsyncWebClient):
    """The thread as Slack keeps it, changed only by calls that succeed.

    The SDK's own `chat_stream` helper runs on it unchanged.
    """

    def __init__(self) -> None:
        super().__init__()
        self.streams: dict[str, str] = {}
        self.open: set[str] = set()
        self.posts: list[str] = []
        self.files: list[str] = []
        self.reacted = False

    def text(self) -> str:
        return "".join(self.streams.values()) + "".join(self.posts)

    async def chat_startStream(self, **kwargs: object) -> AsyncSlackResponse:
        ts = f"1700000001.{len(self.streams):06d}"
        self.streams[ts] = markdown(kwargs.get("chunks"))
        self.open.add(ts)
        return response({"ok": True, "ts": ts})

    async def chat_appendStream(self, **kwargs: object) -> AsyncSlackResponse:
        ts = self._open(kwargs.get("ts"))
        self.streams[ts] += markdown(kwargs.get("chunks"))
        return response({"ok": True, "ts": ts})

    async def chat_stopStream(self, **kwargs: object) -> AsyncSlackResponse:
        ts = self._open(kwargs.get("ts"))
        self.streams[ts] += markdown(kwargs.get("chunks"))
        self.open.discard(ts)
        return response({"ok": True, "ts": ts})

    async def conversations_replies(self, **_: object) -> AsyncSlackResponse:
        streamed = [
            {
                "ts": ts,
                "text": text,
                "streaming_state": "in_progress" if ts in self.open else "completed",
            }
            for ts, text in self.streams.items()
        ]
        return response({"ok": True, "messages": [{"ts": THREAD}, *streamed]})

    async def chat_postMessage(self, **kwargs: object) -> AsyncSlackResponse:
        self.posts.append(str(kwargs.get("text")))
        return response({"ok": True, "ts": "1700000002.000000"})

    async def files_upload_v2(self, **kwargs: object) -> AsyncSlackResponse:
        self.files.append(str(kwargs.get("filename")))
        return response({"ok": True})

    async def reactions_add(self, **_: object) -> AsyncSlackResponse:
        self.reacted = True
        return response({"ok": True})

    async def reactions_remove(self, **_: object) -> AsyncSlackResponse:
        self.reacted = False
        return response({"ok": True})

    def close_itself(self, **kwargs: object) -> None:
        """Slack has closed the message itself, and says so to the call."""
        self.open.discard(str(kwargs["ts"]))
        raise slack_error("message_not_in_streaming_state")

    def _open(self, ts: object) -> str:
        if not isinstance(ts, str) or ts not in self.open:
            raise slack_error("message_not_in_streaming_state")
        return ts


def markdown(chunks: object) -> str:
    """The Markdown text the chunks of a stream call carry."""
    if not isinstance(chunks, list):
        return ""
    return "".join(
        str(getattr(chunk, "text", ""))
        for chunk in chunks
        if getattr(chunk, "type", None) == "markdown_text"
    )


# How any Slack call fails: Slack answers with an error, the connection
# drops again after the SDK's one retry, or the call times out.
SLACK_ERROR = Failure(slack_error("internal_error"))
ANY_CALL = [
    SLACK_ERROR,
    Failure(aiohttp.ServerDisconnectedError()),
    Failure(TimeoutError()),
]
# A message that is full refuses what would make it longer.
FULL = Failure(slack_error("msg_too_long"))


def notes_left(slack: FakeSlack, result: Result) -> tuple[int, ...]:
    """How many notes a failed reply may leave: one, whatever fails but these."""
    match [failure.effect for failure in result.failures(to=slack.chat_stopStream)]:
        # Slack closing the message itself right after a close got no answer looks
        # the same as that close having gone through with the note.
        case [*_, aiohttp.ClientError() | TimeoutError(), last] if (
            last == slack.close_itself
        ):
            return (0, 1)
        # A note that moved on from a full message is in the new one from the start,
        # and is posted as well when Slack will not close that.
        case [*_, full, _] if full is FULL.effect:
            return (1, 2)
    return (1,)


def patches(slack: FakeSlack) -> list[Patch]:
    closed = Failure(slack.close_itself, label="the message closed by Slack")
    return [
        Patch(slack.chat_startStream, failures=ANY_CALL),
        Patch(slack.chat_appendStream, failures=[*ANY_CALL, FULL, closed]),
        Patch(slack.chat_stopStream, failures=[*ANY_CALL, FULL, closed]),
        Patch(slack.chat_postMessage, failures=ANY_CALL),
        Patch(slack.files_upload_v2, failures=ANY_CALL),
        Patch(slack.reactions_add, failures=ANY_CALL),
        Patch(slack.reactions_remove, failures=ANY_CALL),
        Patch(slack.conversations_replies, failures=ANY_CALL),
    ]


def failing_when(when: Callable[..., bool], patch: Patch) -> Patch:
    """The patch, with its failures for the calls `when` holds for only."""
    return Patch(
        patch.function,
        failures=[
            Failure(failure.effect, label=failure.label, when=when)
            for failure in patch.failures
        ],
    )


async def reply(slack: FakeSlack, events: list[ReplyEvent], buffer_size: int) -> None:
    """Render a reply into the thread as an app does, reporting a failure."""
    waiting = WaitingReaction(slack, channel_id=CHANNEL, message_ts=THREAD)
    streamer = RotatingChatStream(
        slack,
        channel=CHANNEL,
        thread_ts=THREAD,
        recipient_team_id="T0AAA0001",
        recipient_user_id="U0AAA0001",
        buffer_size=buffer_size,
    )
    renderer = ReplyRenderer(streamer)
    try:
        await waiting.add()
        for event in events:
            await renderer.handle(event)
        await renderer.finish()
    except Exception:
        logger.exception("Failed to reply")
        await report_reply_failure(
            slack, channel_id=CHANNEL, thread_ts=THREAD, streamer=streamer
        )
    finally:
        await waiting.clear()


PARAGRAPH = "word " * 1200 + "\n\n"

SCENARIOS: dict[str, tuple[list[ReplyEvent], int, int]] = {
    # Every append reaches Slack on its own.
    "unbuffered": ([TextDelta("Hello"), TextDelta(", "), TextDelta("world.")], 1, 1),
    # The SDK holds appends until enough text has gathered.
    "buffered": ([TextDelta(t) for t in ("Hello", ", ", "world", ".")], 8, 1),
    # Past SOFT_MESSAGE_LENGTH the reply moves on to a second message.
    "two messages": (
        [TextDelta(PARAGRAPH), TextDelta(PARAGRAPH), TextDelta("tail.")],
        1,
        2,
    ),
    # A tool shows as a task, and a file goes into the thread beside the reply.
    "tool and file": (
        [
            TextDelta("Let me look."),
            ToolUse(name="search", tool_use_id="t1"),
            ToolResult(tool_use_id="t1", error=False),
            FileOutput(name="report.txt", data=b"data"),
            TextDelta("Done."),
        ],
        1,
        1,
    ),
}


@pytest.mark.parametrize("scenario", SCENARIOS)
def test_one_failed_slack_call_leaves_the_reply_or_a_note_and_nothing_open(
    scenario: str,
):
    events, buffer_size, messages = SCENARIOS[scenario]
    note = note_after_reply(REPLY_FAILURE_TEXT)
    slack = FakeSlack()
    markers = (slack.reactions_add, slack.reactions_remove)

    async def target() -> Exception | None:
        try:
            await reply(slack, events, buffer_size)
        except (SlackApiError, aiohttp.ClientError, TimeoutError) as error:
            return error
        return None

    runs = run(target, patches(slack), reset=[slack, _open_streams.clear])
    # The first run is the one with no call failing.
    happy = next(runs)
    whole, files = slack.text(), list(slack.files)
    for function in (slack.chat_startStream, slack.chat_stopStream, *markers):
        assert happy.calls(to=function)
    assert len(slack.streams) == messages
    texts = [event.text for event in events if isinstance(event, TextDelta)]
    assert whole.startswith(texts[0])
    assert whole.endswith(texts[-1])
    assert REPLY_FAILURE_TEXT not in whole
    assert files == [e.name for e in events if isinstance(e, FileOutput)]

    def only_a_marker_or_one_full_message_failed(result: Result) -> bool:
        return result.failures() == [FULL] or all(
            call.function in markers for call in result.failed_calls()
        )

    # A message whose closing Slack refused twice has nothing left to close
    # it, and neither does one opened with no answer when reading the thread
    # for it fails too; Slack closes such a message itself some minutes
    # later.
    def no_streamed_message_is_left_open(result: Result) -> None:
        closes = result.failed_calls(to=slack.chat_stopStream)
        if len(closes) < 2 and not result.failed_calls(to=slack.conversations_replies):
            assert not slack.open

    def no_reply_is_left_on_the_list_of_those_still_open(result: Result) -> None:
        assert not _open_streams

    def the_reaction_comes_off_unless_taking_it_off_failed(result: Result) -> None:
        if not result.failed_calls(to=slack.reactions_remove):
            assert not slack.reacted

    def no_file_arrives_twice(result: Result) -> None:
        assert len(slack.files) == len(set(slack.files))

    # Only a note that could not be posted fails the reply itself.
    def the_reply_raises_only_when_the_note_could_not_be_posted(result: Result) -> None:
        if result.return_value is not None:
            assert result.failed_calls(to=slack.chat_postMessage)

    def a_reply_that_raised_leaves_the_part_that_arrived(result: Result) -> None:
        if result.return_value is not None:
            text = slack.text()
            assert REPLY_FAILURE_TEXT not in text, text
            assert whole.startswith(text), text

    def a_failed_marker_or_one_full_message_leaves_the_reply_whole(
        result: Result,
    ) -> None:
        if result.return_value is None and only_a_marker_or_one_full_message_failed(
            result
        ):
            assert (slack.text(), slack.files) == (whole, files)

    def a_note_follows_the_part_that_arrived(result: Result) -> None:
        text = slack.text()
        if (
            result.return_value is None
            and not only_a_marker_or_one_full_message_failed(result)
            and REPLY_FAILURE_TEXT in text
        ):
            assert text.count(REPLY_FAILURE_TEXT) in notes_left(slack, result), text
            arrived = text.replace(note, "").replace(REPLY_FAILURE_TEXT, "")
            assert whole.startswith(arrived), text

    def a_thread_with_no_note_holds_the_whole_reply(result: Result) -> None:
        text = slack.text()
        if (
            result.return_value is None
            and not only_a_marker_or_one_full_message_failed(result)
            and REPLY_FAILURE_TEXT not in text
            and 0 not in notes_left(slack, result)
        ):
            assert (text, slack.files) == (whole, files)

    check(
        runs,
        no_streamed_message_is_left_open,
        no_reply_is_left_on_the_list_of_those_still_open,
        the_reaction_comes_off_unless_taking_it_off_failed,
        no_file_arrives_twice,
        the_reply_raises_only_when_the_note_could_not_be_posted,
        a_reply_that_raised_leaves_the_part_that_arrived,
        a_failed_marker_or_one_full_message_leaves_the_reply_whole,
        a_note_follows_the_part_that_arrived,
        a_thread_with_no_note_holds_the_whole_reply,
    )


def test_a_reply_that_fails_midway_ends_with_one_note():
    """The reply has streamed its first part when it fails, and the note is
    left: it closes the message, or, when Slack will not close it, is posted
    on its own. A close that gets no answer may have gone through, and one
    that Slack refuses may go through next time, so either is tried once
    more, and the note is there once either way. The message is left open only when both closes failed."""
    slack = FakeSlack()
    note = note_after_reply(REPLY_FAILURE_TEXT)

    async def fail_midway() -> Exception | None:
        streamer = RotatingChatStream(
            slack,
            channel=CHANNEL,
            thread_ts=THREAD,
            recipient_team_id="T0AAA0001",
            recipient_user_id=None,
            buffer_size=1,
        )
        await streamer.append(markdown_text="Hello")
        try:
            await report_reply_failure(
                slack, channel_id=CHANNEL, thread_ts=THREAD, streamer=streamer
            )
        except (SlackApiError, aiohttp.ClientError, TimeoutError) as error:
            return error
        return None

    stop, post = patches(slack)[2:4]
    runs = run(fail_midway, [stop, post], reset=[slack, _open_streams.clear])
    happy = next(runs)
    assert happy.return_value is None
    assert slack.text() == f"Hello{note}"

    def only_a_note_that_could_not_be_posted_fails_the_report(result: Result) -> None:
        if result.return_value is not None:
            assert result.failed_calls(to=slack.chat_postMessage)

    def the_note_is_left_once(result: Result) -> None:
        if result.return_value is None:
            text = slack.text()
            assert text.count(REPLY_FAILURE_TEXT) in notes_left(slack, result), text

    def the_first_part_is_still_there(result: Result) -> None:
        if result.return_value is None:
            text = slack.text()
            assert text.startswith("Hello"), text

    def the_message_is_left_open_only_when_both_closes_failed(result: Result) -> None:
        if (
            result.return_value is None
            and len(result.failed_calls(to=slack.chat_stopStream)) < 2
        ):
            assert not slack.open

    check(
        runs,
        only_a_note_that_could_not_be_posted_fails_the_report,
        the_note_is_left_once,
        the_first_part_is_still_there,
        the_message_is_left_open_only_when_both_closes_failed,
    )


def test_a_reply_that_fails_ends_with_a_note():
    """A reply that fails, opening, streaming or closing its message, is
    left with the note: it closes the message, or, when Slack will not
    close it, is posted on its own. A close that gets no answer may have
    gone through, and one that Slack refuses may go through next time, so
    either is tried once more, and the message is left open only when two
    closes failed."""
    slack = FakeSlack()

    async def reply() -> tuple[bool, Exception | None]:
        streamer = RotatingChatStream(
            slack,
            channel=CHANNEL,
            thread_ts=THREAD,
            recipient_team_id="T0AAA0001",
            recipient_user_id=None,
            buffer_size=1,
        )
        try:
            await streamer.append(markdown_text="Hello")
            await streamer.stop()
        except (SlackApiError, aiohttp.ClientError, TimeoutError):
            try:
                await report_reply_failure(
                    slack, channel_id=CHANNEL, thread_ts=THREAD, streamer=streamer
                )
            except (SlackApiError, aiohttp.ClientError, TimeoutError) as error:
                return True, error
            return True, None
        return False, None

    runs = run(reply, patches(slack)[:4], reset=[slack, _open_streams.clear])
    happy = next(runs)
    assert happy.return_value == (False, None)
    assert slack.text() == "Hello"

    def the_note_was_left(result: Result) -> bool:
        reported, raised = result.return_value
        return reported and raised is None

    def a_reply_that_did_not_fail_is_whole(result: Result) -> None:
        reported, _ = result.return_value
        if not reported:
            assert slack.text() == "Hello"

    def only_a_note_that_could_not_be_posted_fails_the_report(result: Result) -> None:
        reported, raised = result.return_value
        if reported and raised is not None:
            assert result.failed_calls(to=slack.chat_postMessage)

    def a_reply_that_failed_is_left_with_the_note(result: Result) -> None:
        if the_note_was_left(result):
            text = slack.text()
            assert text.count(REPLY_FAILURE_TEXT) in notes_left(slack, result), text

    def the_note_follows_the_part_that_arrived(result: Result) -> None:
        if the_note_was_left(result):
            text = slack.text()
            arrived = text.split(REPLY_FAILURE_TEXT)[0].rstrip("\n")
            assert "Hello".startswith(arrived), text

    def the_message_is_left_open_only_when_two_closes_failed(result: Result) -> None:
        if (
            the_note_was_left(result)
            and len(result.failed_calls(to=slack.chat_stopStream)) < 2
        ):
            assert not slack.open

    check(
        runs,
        a_reply_that_did_not_fail_is_whole,
        only_a_note_that_could_not_be_posted_fails_the_report,
        a_reply_that_failed_is_left_with_the_note,
        the_note_follows_the_part_that_arrived,
        the_message_is_left_open_only_when_two_closes_failed,
    )


# Moving on from inside a code block opens the block again in the new message.
@pytest.mark.parametrize("opening", ["Hello", "```\n" + "code\n" * 40])
@pytest.mark.parametrize(
    "refused",
    [
        {"markdown_text": " world."},
        {"chunks": [{"type": "task_update", "id": "t1", "title": "Search"}]},
    ],
)
def test_a_reply_with_a_part_still_to_send_ends_with_a_note(
    opening: str, refused: dict
):
    """Slack has refused a part of the reply when the note is left. Where
    the message is full too, both move on to a new message, and the note is
    left even when that message cannot be opened, or refuses the part."""

    class RefusingSlack(FakeSlack):
        refused = False

        async def chat_appendStream(self, **kwargs: object) -> AsyncSlackResponse:
            if not self.refused:
                self.refused = True
                raise slack_error("internal_error")
            return await super().chat_appendStream(**kwargs)

    slack = RefusingSlack()

    async def fail_midway() -> Exception | None:
        streamer = RotatingChatStream(
            slack,
            channel=CHANNEL,
            thread_ts=THREAD,
            recipient_team_id="T0AAA0001",
            recipient_user_id=None,
            buffer_size=1,
        )
        await streamer.append(markdown_text=opening)
        try:
            await streamer.append(**refused)
        except SlackApiError:
            pass
        try:
            await report_reply_failure(
                slack, channel_id=CHANNEL, thread_ts=THREAD, streamer=streamer
            )
        except (SlackApiError, aiohttp.ClientError, TimeoutError) as error:
            return error
        return None

    # Only the calls made once the part has been refused.
    failing = [
        failing_when(lambda **_: slack.refused, patch) for patch in patches(slack)[:4]
    ]
    runs = run(fail_midway, failing, reset=[slack, _open_streams.clear])
    happy = next(runs)
    assert happy.return_value is None
    assert slack.text().count(REPLY_FAILURE_TEXT) == 1

    def only_a_note_that_could_not_be_posted_fails_the_report(result: Result) -> None:
        if result.return_value is not None:
            assert result.failed_calls(to=slack.chat_postMessage)

    def the_note_is_left_once(result: Result) -> None:
        if result.return_value is None:
            text = slack.text()
            assert text.count(REPLY_FAILURE_TEXT) in notes_left(slack, result), text

    def the_message_is_left_open_only_when_two_closes_failed(result: Result) -> None:
        if (
            result.return_value is None
            and len(result.failed_calls(to=slack.chat_stopStream)) < 2
        ):
            assert not slack.open

    check(
        runs,
        only_a_note_that_could_not_be_posted_fails_the_report,
        the_note_is_left_once,
        the_message_is_left_open_only_when_two_closes_failed,
    )


@pytest.mark.parametrize(
    ("opening", "buffer_size"),
    [
        # The note opens the next message.
        ("Hello", 1),
        # The code block is opened again first, and the note is appended.
        ("```\n" + "code\n" * 40, 1),
        # The next message is opened empty, and closed with the note.
        ("word " * 60, 256),
    ],
    ids=["note first", "fence first", "opened empty"],
)
def test_a_note_that_moves_on_from_a_full_message_is_left(
    opening: str, buffer_size: int
):
    """The message is full when the reply fails, so the note goes in a new one,
    or is posted. It is there once when opening that one fails, answered or not,
    even after a close that Slack refused, and it is not left out when Slack closes the new message itself."""

    class FullSlack(FakeSlack):
        async def chat_stopStream(self, **kwargs: object) -> AsyncSlackResponse:
            if len(self.streams) == 1 and markdown(kwargs.get("chunks")):
                raise slack_error("msg_too_long")
            return await super().chat_stopStream(**kwargs)

    slack = FullSlack()

    async def fail_midway() -> Exception | None:
        streamer = RotatingChatStream(
            slack,
            channel=CHANNEL,
            thread_ts=THREAD,
            recipient_team_id="T0AAA0001",
            recipient_user_id=None,
            buffer_size=buffer_size,
        )
        await streamer.append(markdown_text=opening)
        try:
            await report_reply_failure(
                slack, channel_id=CHANNEL, thread_ts=THREAD, streamer=streamer
            )
        except (SlackApiError, aiohttp.ClientError, TimeoutError) as error:
            return error
        return None

    # Only the calls made once the first message is open.
    failing = [
        failing_when(lambda **_: bool(slack.streams), patch)
        for patch in patches(slack)[:4]
    ]
    runs = run(fail_midway, failing, reset=[slack, _open_streams.clear])
    happy = next(runs)
    assert happy.return_value is None
    assert len(slack.streams) == 2
    assert slack.text().count(REPLY_FAILURE_TEXT) == 1

    def only_a_note_that_could_not_be_posted_fails_the_report(result: Result) -> None:
        if result.return_value is not None:
            assert result.failed_calls(to=slack.chat_postMessage)

    def the_note_is_left(result: Result) -> None:
        if result.return_value is None and 0 not in notes_left(slack, result):
            assert REPLY_FAILURE_TEXT in slack.text()

    def the_note_is_there_once_when_opening_its_message_failed(result: Result) -> None:
        # Slack may also have refused one close.
        closes = [f.effect for f in result.failures(to=slack.chat_stopStream)]
        if (
            result.failed_calls(to=slack.chat_startStream)
            and closes in ([], [SLACK_ERROR.effect])
            and not result.failed_calls(to=slack.chat_appendStream)
            and not result.failed_calls(to=slack.chat_postMessage)
        ):
            assert slack.text().count(REPLY_FAILURE_TEXT) == 1, slack.text()

    def the_message_is_left_open_only_when_two_closes_failed(result: Result) -> None:
        if result.return_value is None:
            # The note is appended to the new message before that is closed.
            failed = result.failed_calls(
                to=slack.chat_stopStream
            ) + result.failed_calls(to=slack.chat_appendStream)
            if len(failed) < 2:
                assert not slack.open

    check(
        runs,
        only_a_note_that_could_not_be_posted_fails_the_report,
        the_note_is_left,
        the_note_is_there_once_when_opening_its_message_failed,
        the_message_is_left_open_only_when_two_closes_failed,
    )
