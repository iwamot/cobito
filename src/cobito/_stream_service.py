"""Slack chat streaming with rollover past what one message takes.

Slack caps one streamed message at an undocumented total length (about
12,000 characters, measured 2026-11-27): once the accumulated text would
cross it, chat.appendStream and chat.stopStream fail with `msg_too_long`.
Long replies are normal, so a reply moves on to a fresh streamed
message in the same thread, and the reader sees it continue there.

Where it moves on is chosen where it can be: past SOFT_MESSAGE_LENGTH the
message ends at the next paragraph break outside a code block, so no code
block or table is cut in two. A paragraph that reaches Slack's limit first
is cut where Slack refuses it: the full message is finalized as it stands,
the text the SDK helper had not yet delivered is replayed into the fresh
one, and a code block the cut fell inside is opened again there.

Slack also closes a streamed message itself 10 minutes after it opened, however
much it is appended to, and later calls fail with
`message_not_in_streaming_state`. The reply goes on in a fresh message then
too, from the first text Slack did not take. A task still in progress shows as
failed in the message Slack closed, and its next update shows in the fresh one.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Generator
from contextlib import contextmanager
from dataclasses import replace

from slack_sdk.errors import SlackApiError
from slack_sdk.models.messages.chunk import MarkdownTextChunk
from slack_sdk.web.async_chat_stream import AsyncChatStream
from slack_sdk.web.async_client import AsyncWebClient

from cobito._errors_logic import may_have_gone_through
from cobito._events_logic import MAX_THREAD_REPLIES
from cobito._render_logic import (
    FileOutput,
    ReplyEvent,
    Task,
    plan_event,
    plan_finish,
)
from cobito._stream_logic import (
    SOFT_MESSAGE_LENGTH,
    Call,
    PendingAppend,
    StreamState,
    Unfound,
    closing,
    goes_on_in_a_new_message,
    handed,
    is_no_longer_streaming,
    landed,
    moved_on,
    note_after_reply,
    note_is_left,
    note_was_dropped,
    refused,
    split_point,
    unanswered,
    unfound_message,
    unheld_streaming_message,
)
from cobito._texts import REPLY_FAILURE_TEXT, SHUTDOWN_TEXT

logger = logging.getLogger(__name__)


class RotatingChatStream:
    """A streaming reply that rolls over to a new message when one ends.

    Wraps the SDK's `AsyncChatStream` with the same append/stop surface. On
    `msg_too_long` the current message is finalized as-is (a normal stop, no
    error shown), a new stream opens in the same thread, and the undelivered
    tail continues there. So it does when Slack has closed the message itself,
    10 minutes after it opened.

    The stream opens lazily, on the first append: a run that delivers
    nothing to render (a failure before the first token) leaves no message
    behind. The waiting reaction, not an empty stream, is what shows the run
    is being worked on.
    """

    def __init__(
        self,
        client: AsyncWebClient,
        *,
        channel: str,
        thread_ts: str,
        recipient_team_id: str | None,
        recipient_user_id: str | None,
        buffer_size: int,
    ):
        self._client = client
        self._channel = channel
        self._thread_ts = thread_ts
        self._recipient_team_id = recipient_team_id
        self._recipient_user_id = recipient_user_id
        self._buffer_size = buffer_size
        self._streamer: AsyncChatStream | None = None
        # A shutdown abandons the reply while a call is being waited for, so
        # what the call did is put on the state as it is after the call.
        self._state = StreamState()

    @property
    def ts(self) -> str | None:
        """The current streamed message's timestamp, if one has started."""
        return self._streamer.ts if self._streamer is not None else None

    async def append(
        self,
        *,
        markdown_text: str | None = None,
        chunks: list[dict] | None = None,
    ) -> None:
        """
        Append to the reply, rolling over to a new message if this one is over.

        Args:
            markdown_text (str | None): Markdown to append to the reply.
            chunks (list[dict] | None): Streaming chunks (e.g. task updates).

        Returns:
            None
        """
        if self._state.abandoned:
            return
        if self._streamer is None:
            self._streamer = await self._new_streamer()
            _open_streams.add(self)
        await self._append(markdown_text=markdown_text, chunks=chunks)

    async def _append(
        self, *, markdown_text: str | None, chunks: list[dict] | None
    ) -> None:
        """Append to the open reply, moving on at a break where it is long."""
        if markdown_text and not chunks:
            split = split_point(self._state.text, markdown_text, SOFT_MESSAGE_LENGTH)
            if split is not None:
                at, fence = split
                # The part up to the break is appended as it is: checked
                # again, it would end at the same break.
                if at > 0:
                    await self._append_or_rotate(markdown_text=markdown_text[:at])
                await self._move_on(fence=fence)
                if at < len(markdown_text):
                    await self.append(markdown_text=markdown_text[at:])
                return
        await self._append_or_rotate(markdown_text=markdown_text, chunks=chunks)

    async def upload_file(self, *, name: str, data: bytes) -> None:
        """
        Upload a file the reply hands the person into its thread.

        The file goes beside the streamed message, not into it. An empty one
        is left out with a warning: Slack refuses an empty upload (observed
        by hand in the Slack UI; the API documentation says nothing about
        it), and the failure would cost the whole reply. The warning is for
        whoever made the file, the only one who can fix it.

        Args:
            name (str): The file's name, extension included.
            data (bytes): The file's content.

        Returns:
            None
        """
        if self._state.abandoned:
            return
        if not data:
            logger.warning(f"Skipped an empty file (name: {name})")
            return
        await self._client.files_upload_v2(
            channel=self._channel,
            thread_ts=self._thread_ts,
            filename=name,
            file=data,
        )

    async def stop(
        self,
        *,
        markdown_text: str | None = None,
        chunks: list[dict] | None = None,
        metadata: dict | None = None,
    ) -> None:
        """
        Finalize the reply, rolling over first if the close would overflow.

        A reply that never opened and closes with no new content is a no-op:
        the SDK helper's stop would start a stream just to close it, leaving
        an empty message in the thread. Metadata goes on the message the
        reply ends in, the last one where it rolled over.

        Args:
            markdown_text (str | None): Markdown to append before closing.
            chunks (list[dict] | None): Streaming chunks to close with.
            metadata (dict | None): Message metadata for the final message.

        Returns:
            None
        """
        state = closing(
            self._state,
            PendingAppend(markdown_text, chunks),
            started=self._streamer is not None,
        )
        if state is None:
            return
        # Left here rather than after the close so a shutdown sweep does not
        # close a stream its own caller is already closing.
        _open_streams.discard(self)
        self._state = state
        if self._streamer is None:
            self._streamer = await self._new_streamer()
        try:
            await self._close(
                markdown_text=markdown_text, chunks=chunks, metadata=metadata
            )
        except SlackApiError as error:
            if not goes_on_in_a_new_message(state, error):
                raise
            await self._rotate()
            await self._close(metadata=metadata)

    async def _close(
        self,
        *,
        markdown_text: str | None = None,
        chunks: list[dict] | None = None,
        metadata: dict | None = None,
    ) -> None:
        """Close the current message with what the SDK helper holds and is given."""
        with self._noting_failure(Call.CLOSE):
            await self._require_streamer().stop(
                markdown_text=markdown_text, chunks=chunks, metadata=metadata
            )
        self._state = landed(self._state)

    async def close_unfinished(self, *, markdown_text: str) -> None:
        """
        Close the open message where it stands, saying why.

        For a reply being abandoned rather than finished — a shutdown —
        while the coroutine writing it may still be inside an append. The
        SDK helper clears its buffer only after its own call returns, so a
        `stop` racing that call would read the same buffer and deliver it
        a second time. This goes to the API directly instead: the note is
        the only thing sent, and whatever the helper still holds is
        dropped with the reply it belonged to.

        The stream is left abandoned: a later append or stop on it does
        nothing, so the coroutine that was writing the reply cannot open a
        second message to report the failure it is about to see.

        Args:
            markdown_text (str): Markdown to close the message with.

        Returns:
            None
        """
        # Set before the call: past here the reply is over, and an append
        # or a stop from the coroutine still writing it would land on a
        # message that is closing, or open a second one to report that.
        self._state = replace(self._state, abandoned=True)
        ts = self.ts
        if ts is None:
            return
        await self._client.chat_stopStream(
            channel=self._channel,
            ts=ts,
            chunks=[MarkdownTextChunk(text=markdown_text)],
        )

    @contextmanager
    def _noting_failure(self, call: Call) -> Generator[None]:
        """Put on the state what a call that fails may have done."""
        try:
            yield
        except Exception as error:
            if may_have_gone_through(error):
                self._state = unanswered(self._state, call, opened=self.ts is not None)
            elif isinstance(error, SlackApiError):
                self._state = refused(
                    self._state,
                    opened=self.ts is not None,
                    no_longer_streaming=is_no_longer_streaming(error),
                )
            raise

    async def _rotate(self) -> None:
        """Finalize the message, unless Slack has, and continue in a fresh one.

        Replays the undelivered appends into the new stream directly on the
        SDK helper: if even the replay overflows (a single oversized delta),
        the error propagates to the caller's failure handling rather than
        rotating forever.
        """
        current = self._require_streamer()
        if current.ts is not None:
            ts = current.ts

            async def close() -> None:
                with self._noting_failure(Call.BARE_CLOSE):
                    await self._client.chat_stopStream(channel=self._channel, ts=ts)

            try:
                await _close_making_sure(close, close)
            except SlackApiError as error:
                if not is_no_longer_streaming(error):
                    raise
        logger.debug(
            "Streamed message is full or closed; continuing in a new message "
            "(channel: %s, thread: %s)",
            self._channel,
            self._thread_ts,
        )
        self._state, replay, fence = moved_on(self._state)
        self._streamer = await self._new_streamer()
        if fence is not None:
            await self._append_to_streamer(PendingAppend(fence + "\n", None))
        for count, item in enumerate(replay, start=1):
            await self._append_to_streamer(item, last=count == len(replay))

    async def _append_or_rotate(
        self, *, markdown_text: str | None, chunks: list[dict] | None = None
    ) -> None:
        """Append to the current message, rolling over where Slack refuses."""
        before = self._state
        try:
            await self._append_to_streamer(PendingAppend(markdown_text, chunks))
        except SlackApiError as error:
            if not goes_on_in_a_new_message(before, error):
                raise
            await self._rotate()

    async def _move_on(self, *, fence: str | None) -> None:
        """Finalize the current message at a break and open the next one.

        The SDK helper delivers what it still holds as it stops. Should that
        overflow after all, or Slack have closed the message, the usual rollover takes the message from there,
        and the reply already continues in a fresh one. A break inside a code
        block opens the next message with the block's fence.
        """
        before = self._state
        try:
            await self._close()
        except SlackApiError as error:
            if not goes_on_in_a_new_message(before, error):
                raise
            await self._rotate()
            return
        self._state, _, _ = moved_on(self._state)
        self._streamer = await self._new_streamer()
        if fence is not None:
            await self._append_or_rotate(markdown_text=fence + "\n")

    async def _append_to_streamer(
        self, append: PendingAppend, *, last: bool = False
    ) -> None:
        """Append to the open stream, keeping the append until it lands.

        The SDK helper returns a response only for a call that reached the
        API; a buffered call returns None, leaving the append in the tail
        for a rollover to replay.
        """
        self._state = handed(self._state, append, last=last)
        with self._noting_failure(Call.APPEND):
            response = await self._require_streamer().append(
                markdown_text=append.markdown_text, chunks=append.chunks
            )
        if response is not None:
            self._state = landed(self._state)

    async def _new_streamer(self) -> AsyncChatStream:
        return await self._client.chat_stream(
            channel=self._channel,
            thread_ts=self._thread_ts,
            recipient_team_id=self._recipient_team_id,
            recipient_user_id=self._recipient_user_id,
            task_display_mode="plan",
            buffer_size=self._buffer_size,
        )

    def _require_streamer(self) -> AsyncChatStream:
        if self._streamer is None:
            raise RuntimeError("The stream has not been opened by an append")
        return self._streamer


# The streams with a message open in a thread. A shutdown closes what is
# here: a reply cut off mid-flight would otherwise leave a message streaming
# with nothing to say why. A stream joins on the append that opens it — one
# that never opened has no message to close — and leaves when a caller
# stops it or reports its failure (`report_reply_failure`).
_open_streams: set[RotatingChatStream] = set()


async def close_open_streams(*, markdown_text: str = SHUTDOWN_TEXT) -> None:
    """
    Close every stream still open, appending markdown_text to each.

    For shutdown, once new work has stopped arriving. The replies
    themselves cannot be finished — a reply can run for minutes and a
    stopping container has seconds — so each message is closed where it
    stands, saying so. One that fails to close does not stop the rest.

    Args:
        markdown_text (str): Markdown to append before closing each;
            `SHUTDOWN_TEXT` when omitted.

    Returns:
        None
    """
    note = note_after_reply(markdown_text)
    for stream in list(_open_streams):
        _open_streams.discard(stream)
        try:
            await stream.close_unfinished(markdown_text=note)
        except Exception:
            logger.exception("Failed to close a stream while shutting down")


async def report_reply_failure(
    client: AsyncWebClient,
    *,
    channel_id: str,
    thread_ts: str,
    streamer: RotatingChatStream | None,
    text: str = REPLY_FAILURE_TEXT,
) -> None:
    """
    Report a failed reply in its thread.

    The caller logs the failure itself: its error text can carry internals,
    so the thread gets only the note given here. If the reply has already
    opened a message, the note finishes that message, so no half-open reply
    is left behind; otherwise it is posted as a new reply.

    A close that Slack refuses may go through next time, so it is tried
    once more. A close that gets no answer may have gone through all the
    same, so it is tried once more too: Slack saying the message is no
    longer streaming means the note is already there, and is not posted a
    second time, unless the message may have been closed without it: an
    earlier close of the reply got no answer either, or Slack had said
    before that the message was no longer streaming. Opening the message
    can get no answer too, leaving it open with no timestamp to close it
    by: the thread is read for it, and it is closed with the note. The
    message can be full as well, or closed by Slack itself, and the note then
    goes in a new one, or is posted when no new one opens.

    Args:
        client (AsyncWebClient): The Slack Web API client.
        channel_id (str): The ID of the channel the reply belongs in.
        thread_ts (str): The thread the reply belongs in.
        streamer (RotatingChatStream | None): The reply's stream, if one was
            created.
        text (str): The note to leave; `REPLY_FAILURE_TEXT` when omitted,
            `TIMEOUT_TEXT` for a reply that went quiet.

    Returns:
        None
    """
    # The reply ends here, so a shutdown has nothing of it left to close,
    # even when its message never opened because opening it failed.
    if streamer is not None:
        _open_streams.discard(streamer)
    note_given = streamer is not None and streamer.ts is not None
    if streamer is not None and note_given:

        async def close_with_note() -> None:
            await streamer.stop(markdown_text=note_after_reply(text))

        async def close_again() -> None:
            # The message was full, and the next one failed to open.
            if streamer.ts is None:
                raise RuntimeError("The stream has no message to close")
            if note_was_dropped(streamer._state):
                await close_with_note()
            else:
                await streamer.stop()

        before = streamer._state
        try:
            closed = await _close_even_if_refused(close_with_note, close_again)
            if note_is_left(before, streamer._state, closed=closed):
                return
        except Exception:
            logger.debug("Failed to stop the stream", exc_info=True)
    unfound = (
        unfound_message(streamer._state, note_given=note_given) if streamer else None
    )
    if unfound is not None:
        try:
            if await _close_unanswered_start(
                client,
                channel_id,
                thread_ts,
                None if unfound is Unfound.WITH_NOTE else text,
            ):
                return
        except Exception:
            logger.debug(
                "Failed to close a message opened with no answer", exc_info=True
            )
    await client.chat_postMessage(channel=channel_id, thread_ts=thread_ts, text=text)


async def _close_unanswered_start(
    client: AsyncWebClient, channel_id: str, thread_ts: str, text: str | None
) -> bool:
    """
    Find a message opened with no answer, and close it with the note.

    It is the newest message of the thread still streaming that no open
    reply holds.

    Args:
        client (AsyncWebClient): The Slack Web API client.
        channel_id (str): The ID of the channel the reply belongs in.
        thread_ts (str): The timestamp of the thread the reply belongs in.
        text (str | None): The note, or None when the message was opened with
            it.

    Returns:
        bool: True when such a message was found and closed, or was found and
            holds the note already.
    """
    response = await client.conversations_replies(
        channel=channel_id, ts=thread_ts, limit=MAX_THREAD_REPLIES
    )
    held = {stream.ts for stream in _open_streams}
    ts = unheld_streaming_message(response.get("messages", []), held)
    if ts is None:
        return False

    if text is None:

        async def close() -> None:
            await client.chat_stopStream(channel=channel_id, ts=ts)

        try:
            await _close_even_if_refused(close, close)
        except Exception:
            # Slack closes it itself some minutes later.
            logger.debug("Failed to close a message with its note", exc_info=True)
        return True

    async def close_with_note() -> None:
        await client.chat_stopStream(
            channel=channel_id,
            ts=ts,
            chunks=[MarkdownTextChunk(text=note_after_reply(text))],
        )

    # Closed already or not, the note is there: only these closes carry it.
    await _close_even_if_refused(close_with_note, close_with_note)
    return True


async def _close_even_if_refused(
    close: Callable[[], Awaitable[object]], again: Callable[[], Awaitable[object]]
) -> bool:
    """
    Close a streamed message, closing it again when Slack refuses, too.

    A close that Slack refuses may go through next time, unless what it
    says is that the message is no longer streaming. One that may have gone
    through has been tried again already.

    Args:
        close (Callable[[], Awaitable[object]]): Closes the message.
        again (Callable[[], Awaitable[object]]): Closes it again.

    Returns:
        bool: What `_close_making_sure` returns.

    Raises:
        Exception: What the last close raises.
    """
    try:
        return await _close_making_sure(close, again)
    except SlackApiError as error:
        if is_no_longer_streaming(error) or may_have_gone_through(error):
            raise
        logger.debug("Slack refused to stop the stream", exc_info=True)
        return await _close_making_sure(again, again)


async def _close_making_sure(
    close: Callable[[], Awaitable[object]], again: Callable[[], Awaitable[object]]
) -> bool:
    """
    Close a streamed message, closing it again when the close gets no answer.

    A close that loses its connection, times out, or is answered by a page
    in Slack's place may have gone through all the same
    (`may_have_gone_through`). Closing again tells: Slack saying the message
    is no longer streaming means it was closed already, by the first close
    or by an earlier one.

    Args:
        close (Callable[[], Awaitable[object]]): Closes the message.
        again (Callable[[], Awaitable[object]]): Closes it again.

    Returns:
        bool: True when these closes closed the message, False when Slack
            said on closing again that it was closed already.

    Raises:
        Exception: What the close raises, or, after one with no answer,
            what closing again raises.
    """
    try:
        await close()
    except Exception as error:
        if not may_have_gone_through(error):
            raise
        logger.debug("No answer to closing a message", exc_info=True)
        try:
            await again()
        except SlackApiError as error:
            if not is_no_longer_streaming(error):
                raise
            return False
    return True


class ReplyRenderer:
    """Streams a reply's events into a `RotatingChatStream`.

    Text is appended as Markdown, and each tool call shows as a task, in
    progress while it runs and complete (or failed) once it ends. Thinking
    shows as a task until the model writes or calls a tool. A file is
    uploaded into the thread as it arrives. An app
    whose events include kinds of its own handles those itself and hands
    the rest here.
    """

    def __init__(self, streamer: RotatingChatStream) -> None:
        """
        Bind the renderer to the reply's stream.

        Args:
            streamer (RotatingChatStream): The stream for this reply.
        """
        self._streamer = streamer
        self._active: Task | None = None

    async def handle(self, event: ReplyEvent) -> None:
        """
        Append what one event shows.

        Args:
            event (ReplyEvent): A `TextDelta`, `ToolUse`, `Thinking`,
                `ToolResult`, or `FileOutput`.

        Returns:
            None
        """
        if isinstance(event, FileOutput):
            await self._streamer.upload_file(name=event.name, data=event.data)
            return
        self._active, appends = plan_event(self._active, event)
        for append in appends:
            await self._streamer.append(
                markdown_text=append.markdown_text, chunks=append.chunks
            )

    async def finish(self, *, metadata: dict | None = None) -> None:
        """
        Close the reply, completing the task of any tool still showing.

        A reply whose events stopped with an exception is not finished here;
        the caller reports the failure instead (`report_reply_failure`).

        Args:
            metadata (dict | None): Message metadata for the reply's last
                message.

        Returns:
            None
        """
        await self._streamer.stop(chunks=plan_finish(self._active), metadata=metadata)
