"""What reporting a failed reply leaves in its thread when a Slack call fails.

Slack is a fake that keeps the thread's state. Each run fails one of the
calls `report_reply_failure` makes, at every position and in every way that
call can fail, and, once more, each call made after that failure. Appending
to or closing a message can also find that Slack has closed it itself.

Whatever fails, the note is there once, and no streamed message is left open
unless Slack refused to close it twice. The report raises only when the note
itself could not be posted.
"""

import contextlib
import logging
from collections.abc import Callable

import aiohttp
import pytest
from footfault import Failure, Patch, Result, check, run
from slack_sdk.errors import SlackApiError
from slack_sdk.web.async_client import AsyncWebClient
from slack_sdk.web.async_slack_response import AsyncSlackResponse

from cobito import (
    RotatingChatStream,
    report_reply_failure,
)
from cobito._stream import _open_streams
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
        return response({"ok": True, "ts": self._start(kwargs.get("chunks"))})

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
        if not kwargs.get("file"):
            raise slack_error("file_uploads_empty")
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

    def start_unanswered(self, **kwargs: object) -> None:
        """The message opens, and the call times out before Slack says so."""
        self._start(kwargs.get("chunks"))
        raise TimeoutError

    def _start(self, chunks: object) -> str:
        ts = f"1700000001.{len(self.streams):06d}"
        self.streams[ts] = markdown(chunks)
        self.open.add(ts)
        return ts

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
    unanswered = Failure(
        slack.start_unanswered, label="the message opened with no answer"
    )
    return [
        Patch(slack.chat_startStream, failures=[*ANY_CALL, unanswered]),
        Patch(slack.chat_appendStream, failures=[*ANY_CALL, FULL, closed]),
        Patch(slack.chat_stopStream, failures=[*ANY_CALL, FULL, closed]),
        Patch(slack.chat_postMessage, failures=ANY_CALL),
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


LOST = "Lost"
TASK = {"type": "task_update", "id": "t1", "title": "Search"}
CODE = "```\n" + "code\n" * 40


@pytest.mark.parametrize(
    ("opening", "buffer_size", "refused", "full"),
    [
        # The reply fails before it says anything.
        (None, 1, None, False),
        # Its message opens, and the answer to that is lost.
        (LOST, 1, None, False),
        # The reply has streamed its first part when it fails.
        ("Hello", 1, None, False),
        # Slack has refused a part of it, which is still to be sent. Moving on
        # from inside a code block opens the block again in the new message.
        ("Hello", 1, {"markdown_text": " world."}, False),
        (CODE, 1, {"markdown_text": " world."}, False),
        ("Hello", 1, {"chunks": [TASK]}, False),
        (CODE, 1, {"chunks": [TASK]}, False),
        # The message is full, so the note goes in a new one: it opens it, is
        # appended once the code block is opened again, or closes it, when it
        # was opened empty.
        ("Hello", 1, None, True),
        (CODE, 1, None, True),
        ("word " * 60, 256, None, True),
    ],
)
def test_a_failed_reply_ends_with_a_note_once(
    opening: str | None, buffer_size: int, refused: dict | None, full: bool
):
    """The note closes the message, or a new one when that is full, or is
    posted when Slack will not have it there. A close that gets no answer may
    have gone through, and one that Slack refuses may go through next time, so
    either is tried once more."""

    class FailingSlack(FakeSlack):
        reply_failed = False

        async def chat_startStream(self, **kwargs: object) -> AsyncSlackResponse:
            if opening == LOST and not self.reply_failed:
                self.start_unanswered(**kwargs)
            return await super().chat_startStream(**kwargs)

        async def chat_appendStream(self, **kwargs: object) -> AsyncSlackResponse:
            if refused and not self.reply_failed:
                self.reply_failed = True
                raise slack_error("internal_error")
            return await super().chat_appendStream(**kwargs)

        async def chat_stopStream(self, **kwargs: object) -> AsyncSlackResponse:
            if full and len(self.streams) == 1 and markdown(kwargs.get("chunks")):
                raise slack_error("msg_too_long")
            return await super().chat_stopStream(**kwargs)

    slack = FailingSlack()

    async def fail_midway() -> Exception | None:
        streamer = RotatingChatStream(
            slack,
            channel=CHANNEL,
            thread_ts=THREAD,
            recipient_team_id="T0AAA0001",
            recipient_user_id=None,
            buffer_size=buffer_size,
        )
        if opening:
            with contextlib.suppress(TimeoutError):
                await streamer.append(markdown_text=opening)
        if refused:
            with contextlib.suppress(SlackApiError):
                await streamer.append(**refused)
        slack.reply_failed = True
        try:
            await report_reply_failure(
                slack, channel_id=CHANNEL, thread_ts=THREAD, streamer=streamer
            )
        except (SlackApiError, aiohttp.ClientError, TimeoutError) as error:
            return error
        return None

    # Only the calls that report the failure.
    failing = [
        failing_when(lambda **_: slack.reply_failed, patch) for patch in patches(slack)
    ]
    runs = run(fail_midway, failing, reset=[slack, _open_streams.clear])
    happy = next(runs)
    assert happy.return_value is None
    assert len(slack.streams) == (2 if full else 1 if opening else 0)
    assert slack.text().startswith(opening or REPLY_FAILURE_TEXT)
    assert slack.text().count(REPLY_FAILURE_TEXT) == 1

    def only_a_note_that_could_not_be_posted_fails_the_report(result: Result) -> None:
        if result.return_value is not None:
            assert result.failed_calls(to=slack.chat_postMessage)

    def the_first_part_is_still_there(result: Result) -> None:
        assert slack.text().startswith(opening or "")

    def the_note_is_left_once(result: Result) -> None:
        allowed = notes_left(slack, result)
        # A message opened with the note and no answer cannot be told of when
        # the thread cannot be read, so the note is posted as well.
        if result.failed_calls(to=slack.conversations_replies):
            allowed = (*allowed, 2)
        if result.return_value is not None:
            allowed = (0, *allowed)
        # The new message may have the note and not close, or not say that it
        # has it; the note is then posted as well.
        closes = [f.effect for f in result.failures(to=slack.chat_stopStream)]
        if full and (
            result.failed_calls(to=slack.chat_appendStream)
            or closes not in ([], [SLACK_ERROR.effect])
        ):
            allowed = (*allowed, 2)
        assert slack.text().count(REPLY_FAILURE_TEXT) in allowed, slack.text()

    def the_message_is_left_open_only_when_two_closes_failed(result: Result) -> None:
        failed = result.failed_calls(to=slack.chat_stopStream)
        if full:
            # The note is appended to the new message before that is closed.
            failed = [*failed, *result.failed_calls(to=slack.chat_appendStream)]
        # One opened with no answer is found by reading the thread.
        unread = result.failed_calls(to=slack.conversations_replies)
        assert not slack.open or len(failed) >= 2 or unread or result.return_value, (
            slack.open
        )

    check(
        runs,
        only_a_note_that_could_not_be_posted_fails_the_report,
        the_first_part_is_still_there,
        the_note_is_left_once,
        the_message_is_left_open_only_when_two_closes_failed,
    )
