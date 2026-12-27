"""What a reply leaves in its thread when a Slack call fails.

A reply here is run the way an app runs one: the waiting reaction goes on,
the agent's events are rendered by `ReplyRenderer` into a
`RotatingChatStream`, and a failure is reported with `report_reply_failure`
before the reaction comes off. Slack is a fake that keeps the thread's
state, and each run fails one of its calls, at every position and in every
way that call can fail, and, once more, each call made after that failure,
such as the post of the failure note. Putting the reaction on and opening,
appending to or closing a message can also fail after Slack has done them,
with only the answer lost, and appending to or closing one can find that
Slack has closed it itself.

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
from dataclasses import replace

import aiohttp
import pytest
from footfault import Boundary, Case, Failure, cases, check, only_when, raises, restores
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

    def _open(self, ts: object) -> str:
        if not isinstance(ts, str) or ts not in self.open:
            raise slack_error("message_not_in_streaming_state")
        return ts


def starts_over(slack: FakeSlack) -> Callable[[], None]:
    """Make a `before` that leaves the thread as it is now, and no reply open."""
    put_back = restores(slack)

    def before() -> None:
        put_back()
        _open_streams.clear()

    return before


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
SLACK_ERROR = raises(lambda: slack_error("internal_error"))
ANY_CALL = [
    SLACK_ERROR,
    raises(lambda: aiohttp.ServerDisconnectedError()),
    raises(lambda: TimeoutError()),
]
# A message that is full refuses what would make it longer.
FULL = raises(lambda: slack_error("msg_too_long"))

# Slack does the call, and its answer is lost on the way back.
LOST = raises(TimeoutError, answered=True)


MARKERS = ("reactions_add", "reactions_remove")


def without_repeat(arrived: str, whole: str) -> str:
    """What arrived, less the part it ends on twice when that part was sent
    again: an append whose answer was lost is sent again with the note,
    and when it had gone through, it is in the message twice."""
    for size in range(1, len(arrived) // 2 + 1):
        part = arrived[-size:]
        once = arrived[:-size]
        if once.endswith(part) and whole.startswith(once):
            return once
    return arrived


def notes_left(case: Case) -> tuple[int, ...]:
    """How many notes a failed reply may leave: one, or two once two of its
    closes got no answer, since either may be the one that went through,
    and the note is posted rather than left out."""
    unanswered = [
        call
        for call in case.failed("chat_stopStream")
        if call.failure not in (SLACK_ERROR, FULL)
    ]
    return (1, 2) if len(unanswered) >= 2 else (1,)


def closed_by_slack(slack: FakeSlack) -> Failure:
    """Slack has closed the message itself, and says so to the call."""

    def act(**kwargs: object) -> None:
        slack.open.discard(str(kwargs["ts"]))
        raise slack_error("message_not_in_streaming_state")

    return Failure("the message closed by Slack", act)


def boundaries(slack: FakeSlack) -> list[Boundary]:
    closed = closed_by_slack(slack)
    return [
        Boundary(slack, "chat_startStream", failures=[*ANY_CALL, LOST]),
        Boundary(slack, "chat_appendStream", failures=[*ANY_CALL, FULL, LOST, closed]),
        Boundary(
            slack,
            "chat_stopStream",
            failures=[*ANY_CALL, FULL, LOST, closed],
        ),
        Boundary(slack, "chat_postMessage", failures=ANY_CALL),
        Boundary(slack, "files_upload_v2", failures=ANY_CALL),
        Boundary(
            slack,
            "reactions_add",
            failures=[*ANY_CALL, LOST],
        ),
        Boundary(slack, "reactions_remove", failures=ANY_CALL),
        Boundary(slack, "conversations_replies", failures=ANY_CALL),
    ]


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

    async def run() -> Exception | None:
        try:
            await reply(slack, events, buffer_size)
        except (SlackApiError, aiohttp.ClientError, TimeoutError) as error:
            return error
        return None

    runs = cases(
        run, boundaries(slack), before=starts_over(slack), second_failures="all"
    )
    # Each case is checked as it is yielded, while the thread is as its run
    # left it. The first is the run with no call failing.
    happy = next(runs)
    whole, files = slack.text(), list(slack.files)
    assert {call.boundary.name for call in happy.calls} >= {
        "chat_startStream",
        "chat_stopStream",
        *MARKERS,
    }
    assert len(slack.streams) == messages
    texts = [event.text for event in events if isinstance(event, TextDelta)]
    assert whole.startswith(texts[0])
    assert whole.endswith(texts[-1])
    assert REPLY_FAILURE_TEXT not in whole
    assert files == [e.name for e in events if isinstance(e, FileOutput)]

    def only_a_marker_or_one_full_message_failed(case: Case) -> bool:
        first, *later = failed = case.failed_calls
        return all(call.boundary.name in MARKERS for call in failed) or (
            not later and first.failure is FULL
        )

    # A message whose closing Slack refused twice has nothing left to close
    # it, and neither does one opened with no answer when reading the thread
    # for it fails too; Slack closes such a message itself some minutes
    # later.
    def no_streamed_message_is_left_open(case: Case) -> None:
        only_when(len(case.failed("chat_stopStream")) < 2)
        only_when(not case.failed("conversations_replies"))
        assert not slack.open

    def no_reply_is_left_on_the_list_of_those_still_open(case: Case) -> None:
        assert not _open_streams

    def the_reaction_comes_off_unless_taking_it_off_failed(case: Case) -> None:
        only_when(not case.failed("reactions_remove"))
        assert not slack.reacted

    def no_file_arrives_twice(case: Case) -> None:
        assert len(slack.files) == len(set(slack.files))

    # Only a note that could not be posted fails the reply itself.
    def the_reply_raises_only_when_the_note_could_not_be_posted(case: Case) -> None:
        only_when(case.result is not None)
        assert case.then_call is not None
        assert case.then_call.boundary.name == "chat_postMessage"

    def a_reply_that_raised_leaves_the_part_that_arrived(case: Case) -> None:
        only_when(case.result is not None)
        text = slack.text()
        assert REPLY_FAILURE_TEXT not in text, text
        assert whole.startswith(text), text

    def a_failed_marker_or_one_full_message_leaves_the_reply_whole(case: Case) -> None:
        only_when(case.result is None)
        only_when(only_a_marker_or_one_full_message_failed(case))
        assert (slack.text(), slack.files) == (whole, files)

    def a_note_follows_the_part_that_arrived(case: Case) -> None:
        text = slack.text()
        only_when(case.result is None)
        only_when(not only_a_marker_or_one_full_message_failed(case))
        only_when(REPLY_FAILURE_TEXT in text)
        assert text.count(REPLY_FAILURE_TEXT) in notes_left(case), text
        arrived = text.replace(note, "").replace(REPLY_FAILURE_TEXT, "")
        if any(call.failure is LOST for call in case.failed("chat_appendStream")):
            arrived = without_repeat(arrived, whole)
        assert whole.startswith(arrived), text

    def a_thread_with_no_note_holds_the_whole_reply(case: Case) -> None:
        text = slack.text()
        only_when(case.result is None)
        only_when(not only_a_marker_or_one_full_message_failed(case))
        only_when(REPLY_FAILURE_TEXT not in text)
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
    more, and the note is there once either way, unless closing again failed
    too. The message is left open only when both closes failed."""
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

    stop, post = boundaries(slack)[2:4]
    closed = stop.failures[-1]
    runs = cases(
        fail_midway, [stop, post], before=starts_over(slack), second_failures=True
    )
    happy = next(runs)
    assert happy.result is None
    assert slack.text() == f"Hello{note}"

    def only_a_note_that_could_not_be_posted_fails_the_report(case: Case) -> None:
        only_when(case.result is not None)
        assert case.failed_calls[-1].boundary.name == "chat_postMessage"

    def the_note_is_there_once_unless_closing_again_failed_too(case: Case) -> None:
        only_when(case.result is None)
        text = slack.text()
        closes = [call.failure for call in case.failed("chat_stopStream")]
        # When a close got no answer and closing again failed too, whether
        # the message closed cannot be told, and the note is posted rather
        # than left out.
        unknown = len(closes) == 2 and closes[0] is not SLACK_ERROR
        # A note that rolled over to a new message, which Slack then would
        # not close, is posted on its own as well.
        rolled_over = closes[:1] == [FULL] and closes[1:] == [SLACK_ERROR]
        notes = (1, 2) if unknown or rolled_over else (1,)
        # Slack closing the message itself right after a close got no answer
        # looks the same as that close having gone through with the note.
        if unknown and closes[0] is not FULL and closes[1] is closed:
            notes = (0, 1)
        assert text.count(REPLY_FAILURE_TEXT) in notes, text

    def the_first_part_is_still_there(case: Case) -> None:
        only_when(case.result is None)
        text = slack.text()
        assert text.startswith("Hello"), text

    def the_message_is_left_open_only_when_both_closes_failed(case: Case) -> None:
        only_when(case.result is None)
        only_when(len(case.failed("chat_stopStream")) < 2)
        assert not slack.open

    check(
        runs,
        only_a_note_that_could_not_be_posted_fails_the_report,
        the_note_is_there_once_unless_closing_again_failed_too,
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

    runs = cases(
        reply, boundaries(slack)[:4], before=starts_over(slack), second_failures="all"
    )
    happy = next(runs)
    assert happy.result == (False, None)
    assert slack.text() == "Hello"

    def the_note_was_left(case: Case) -> bool:
        reported, raised = case.result
        return reported and raised is None

    def a_reply_that_did_not_fail_is_whole(case: Case) -> None:
        reported, _ = case.result
        only_when(not reported)
        assert slack.text() == "Hello"

    def only_a_note_that_could_not_be_posted_fails_the_report(case: Case) -> None:
        reported, raised = case.result
        only_when(reported)
        only_when(raised is not None)
        assert case.failed_calls[-1].boundary.name == "chat_postMessage"

    def a_reply_that_failed_is_left_with_the_note(case: Case) -> None:
        only_when(the_note_was_left(case))
        text = slack.text()
        assert text.count(REPLY_FAILURE_TEXT) in notes_left(case), text

    def the_note_follows_the_part_that_arrived(case: Case) -> None:
        only_when(the_note_was_left(case))
        text = slack.text()
        arrived = text.split(REPLY_FAILURE_TEXT)[0].rstrip("\n")
        assert "Hello".startswith(arrived), text

    def the_message_is_left_open_only_when_two_closes_failed(case: Case) -> None:
        only_when(the_note_was_left(case))
        only_when(len(case.failed("chat_stopStream")) < 2)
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

    start, append, stop, post = [
        replace(
            boundary,
            # Only the calls made once the part has been refused.
            failures=[
                replace(failure, when=lambda **_: slack.refused)
                for failure in boundary.failures
            ],
        )
        for boundary in boundaries(slack)[:4]
    ]
    unanswered, closed = stop.failures[1:3], stop.failures[-1]
    runs = cases(
        fail_midway,
        [start, append, stop, post],
        before=starts_over(slack),
        second_failures=True,
    )
    happy = next(runs)
    assert happy.result is None
    assert slack.text().count(REPLY_FAILURE_TEXT) == 1

    def only_a_note_that_could_not_be_posted_fails_the_report(case: Case) -> None:
        only_when(case.result is not None)
        assert case.failed_calls[-1].boundary.name == "chat_postMessage"

    def the_note_is_left(case: Case) -> None:
        only_when(case.result is None)
        closes = [call.failure for call in case.failed("chat_stopStream")]
        # Slack closing the message itself right after a close got no answer
        # looks the same as that close having gone through with the note.
        only_when(
            not (len(closes) == 2 and closes[1] is closed and closes[0] in unanswered)
        )
        assert REPLY_FAILURE_TEXT in slack.text()

    def the_message_is_left_open_only_when_two_closes_failed(case: Case) -> None:
        only_when(case.result is None)
        only_when(len(case.failed("chat_stopStream")) < 2)
        assert not slack.open

    check(
        runs,
        only_a_note_that_could_not_be_posted_fails_the_report,
        the_note_is_left,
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

    start, append, stop, post = [
        replace(
            boundary,
            # Only the calls made once the first message is open.
            failures=[
                replace(failure, when=lambda **_: bool(slack.streams))
                for failure in boundary.failures
            ],
        )
        for boundary in boundaries(slack)[:4]
    ]
    refused, closed = stop.failures[0], stop.failures[-1]
    unanswered = stop.failures[1:3]
    runs = cases(
        fail_midway,
        [start, append, stop, post],
        before=starts_over(slack),
        second_failures=True,
    )
    happy = next(runs)
    assert happy.result is None
    assert len(slack.streams) == 2
    assert slack.text().count(REPLY_FAILURE_TEXT) == 1

    def only_a_note_that_could_not_be_posted_fails_the_report(case: Case) -> None:
        only_when(case.result is not None)
        assert case.failed_calls[-1].boundary.name == "chat_postMessage"

    def the_note_is_left(case: Case) -> None:
        only_when(case.result is None)
        closes = [call.failure for call in case.failed("chat_stopStream")]
        # Slack closing the message itself right after a close got no answer
        # looks the same as that close having gone through with the note.
        only_when(
            not (len(closes) == 2 and closes[1] is closed and closes[0] in unanswered)
        )
        assert REPLY_FAILURE_TEXT in slack.text()

    def the_note_is_there_once_when_opening_its_message_failed(case: Case) -> None:
        only_when(case.failed("chat_startStream"))
        others = [
            call.failure
            for call in case.failed_calls
            if call.boundary.name != "chat_startStream"
        ]
        only_when(others in ([], [refused]))
        assert slack.text().count(REPLY_FAILURE_TEXT) == 1, slack.text()

    def the_message_is_left_open_only_when_two_closes_failed(case: Case) -> None:
        only_when(case.result is None)
        # The note is appended to the new message before that is closed.
        failed = case.failed("chat_stopStream") + case.failed("chat_appendStream")
        only_when(len(failed) < 2)
        assert not slack.open

    check(
        runs,
        only_a_note_that_could_not_be_posted_fails_the_report,
        the_note_is_left,
        the_note_is_there_once_when_opening_its_message_failed,
        the_message_is_left_open_only_when_two_closes_failed,
    )
