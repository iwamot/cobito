"""Slack chat streaming with rollover past what one message takes.

Slack caps one streamed message at an undocumented total length (about
12,000 characters, measured 2026-11-27): once the accumulated text would
cross it, chat.appendStream and chat.stopStream fail with `msg_too_long`.
Long replies are normal, so a reply moves on to a fresh streamed
message in the same thread, and the reader sees it continue there.

Where it moves on is chosen where it can be: past SOFT_MESSAGE_LENGTH the
message ends at the next paragraph break, so no table is cut in two, or in a
code block at the end of a line, the block being opened again in the fresh
message. A paragraph that reaches Slack's limit first is cut where Slack
refuses it: the full message is closed as it stands, and what it did not take
opens the fresh one.

Slack also closes a streamed message itself 10 minutes after it opened, however
much it is appended to, and later calls fail with
`message_not_in_streaming_state`. The reply goes on in a fresh message then
too, from the first text Slack did not take. A task still in progress shows as
failed in the message Slack closed, and its next update shows in the fresh one.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncGenerator, Callable
from contextlib import asynccontextmanager
from weakref import WeakSet

from slack_sdk.web.async_client import AsyncWebClient

from cobito._fields_logic import NoTimestampError, entries_in, ts_of_message
from cobito._stream_logic import (
    Add,
    Close,
    Find,
    Outcome,
    Post,
    Start,
    Step,
    StreamState,
    after,
    finishing,
    given_up,
    next_step,
    read_outcome,
    stopped,
    unheld_streaming_message,
    with_more,
)
from cobito._texts import REPLY_FAILURE_TEXT
from cobito._threads_logic import MAX_THREAD_REPLIES

logger = logging.getLogger(__name__)

# How long a message whose opening got no answer is given to show in the thread.
_LOOK_AFTER_SECONDS = 1.0

# Every stream there is, to tell a message that one of them writes from one
# that nobody does.
_streams: WeakSet[RotatingChatStream] = WeakSet()


class RotatingChatStream:
    """A reply streamed into a thread, going on in a new message when one ends.

    It has the append/stop surface of the SDK's `AsyncChatStream`. On
    `msg_too_long` the current message is closed as it is (a normal stop, no
    error shown), and the reply goes on in a new one in the same thread. So it
    does when Slack has closed the message itself, 10 minutes after it opened.

    Open one with `streamed_reply`, which sees to how it ends. Nothing is sent
    before there is enough of the reply to show, and one task writes it at a
    time.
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
        self._state = StreamState()
        _streams.add(self)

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
        await self._go_on(
            with_more(self._state, markdown_text=markdown_text, chunks=chunks)
        )

    async def upload_file(self, *, name: str, data: bytes) -> None:
        """
        Upload a file the reply hands the person into its thread.

        The file goes beside the streamed message, not into it. Slack refuses
        an empty one, which `ReplyRenderer` leaves out.

        Args:
            name (str): The file's name, extension included.
            data (bytes): The file's content.

        Returns:
            None
        """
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
        Finish the reply, rolling over first if the close would overflow.

        A reply that was given nothing to show leaves nothing in the thread.
        Metadata goes on the message the reply ends in, the last one where it
        rolled over.

        Args:
            markdown_text (str | None): Markdown to append before closing.
            chunks (list[dict] | None): Streaming chunks to close with.
            metadata (dict | None): Message metadata for the final message.

        Returns:
            None
        """
        await self._go_on(
            finishing(
                self._state,
                markdown_text=markdown_text,
                chunks=chunks,
                metadata=metadata,
            )
        )

    async def _end_with(self, note: str) -> None:
        """End the reply with a note, or post the note if it cannot be."""
        await self._try_to_end(given_up(self._state, note))

    async def _end_as_stopped(self) -> None:
        """End the reply because the app stops."""
        await self._try_to_end(stopped(self._state))

    async def _try_to_end(self, state: StreamState) -> None:
        """Take the reply to its end; the thread is left as it is where that fails."""
        try:
            await self._go_on(state)
        except Exception:
            logger.exception("Could not tell a thread how its reply ended")

    async def _go_on(self, state: StreamState) -> None:
        """Take the reply from a state to where no step is left."""
        self._state = state
        while (step := next_step(self._state, self._buffer_size)) is not None:
            await self._take(step)

    async def _take(self, step: Step) -> None:
        """Take a step, and note what came of it."""
        try:
            ts = await self._ask(step)
        except asyncio.CancelledError:
            # Slack may have done it all the same.
            self._state = after(self._state, step, Outcome.UNANSWERED)
            raise
        except Exception as error:
            self._state = after(self._state, step, read_outcome(error))
            if self._state.failed:
                raise
            logger.debug("Slack did not take %s", type(step).__name__, exc_info=True)
        else:
            self._state = after(self._state, step, Outcome.TAKEN, ts=ts)

    async def _ask(self, step: Step) -> str | None:
        """Ask a step of Slack, and give the message it opened or found, if any."""
        match step:
            case Start():
                started = await self._client.chat_startStream(
                    channel=self._channel,
                    thread_ts=self._thread_ts,
                    recipient_team_id=self._recipient_team_id,
                    recipient_user_id=self._recipient_user_id,
                    task_display_mode="plan",
                    chunks=list(step.chunks),
                )
                ts = ts_of_message(started.data)
                if isinstance(ts, NoTimestampError):
                    raise ts
                return ts
            case Add():
                await self._client.chat_appendStream(
                    channel=self._channel, ts=step.message.ts, chunks=list(step.chunks)
                )
            case Close():
                await self._client.chat_stopStream(
                    channel=self._channel,
                    ts=step.message.ts,
                    chunks=list(step.chunks),
                    metadata=step.metadata,
                )
            case Find():
                return await self._find()
            case Post():
                await self._client.chat_postMessage(
                    channel=self._channel, thread_ts=self._thread_ts, text=step.text
                )
        return None

    async def _find(self) -> str | None:
        """Look in the thread for the message whose opening got no answer."""
        await asyncio.sleep(_LOOK_AFTER_SECONDS)
        thread = await self._client.conversations_replies(
            channel=self._channel, ts=self._thread_ts, limit=MAX_THREAD_REPLIES
        )
        return unheld_streaming_message(
            entries_in(thread.data, "messages"), [stream._state for stream in _streams]
        )


@asynccontextmanager
async def streamed_reply(
    client: AsyncWebClient,
    *,
    channel: str,
    thread_ts: str,
    recipient_team_id: str | None,
    recipient_user_id: str | None,
    buffer_size: int,
    note_for: Callable[[Exception], str] = lambda _: REPLY_FAILURE_TEXT,
) -> AsyncGenerator[RotatingChatStream]:
    """
    Stream a reply into a thread, and see to how it ends.

    Hold everything the reply takes in the block, reading the conversation
    included. However it ends, the thread then shows the whole reply, or as
    much of it as there is and a note saying why:

    - when the block ends, the reply is finished, if `stop` has not done so;
    - when it fails, the reply ends with what `note_for` says of the failure;
    - when it is cancelled, as asyncio does as the app stops, the reply ends
      with `SHUTDOWN_TEXT`, unless it is whole.

    The failure or the cancellation goes on from there. A reply that was given
    nothing to show leaves nothing in the thread but the note, if any.

    Args:
        client (AsyncWebClient): The Slack Web API client.
        channel (str): The ID of the channel.
        thread_ts (str): The thread to reply in.
        recipient_team_id (str | None): The workspace of whom the reply shows
            to as it is written.
        recipient_user_id (str | None): Who that is.
        buffer_size (int): How much Markdown to gather before it is sent.
        note_for (Callable[[Exception], str]): Words the note for a failure. A
            failure's own text can carry internals, so it is not shown.

    Yields:
        RotatingChatStream: The reply, to write into.
    """
    stream = RotatingChatStream(
        client,
        channel=channel,
        thread_ts=thread_ts,
        recipient_team_id=recipient_team_id,
        recipient_user_id=recipient_user_id,
        buffer_size=buffer_size,
    )
    # The app may stop while a failure is being told, so that is the outer one.
    async with _stop_told(stream), _failure_told(stream, note_for):
        yield stream
        await stream.stop()


@asynccontextmanager
async def _failure_told(
    stream: RotatingChatStream, note_for: Callable[[Exception], str]
) -> AsyncGenerator[None]:
    """Have a reply end with a note when the body fails."""
    try:
        yield
    except Exception as error:
        await stream._end_with(note_for(error))
        raise


@asynccontextmanager
async def _stop_told(stream: RotatingChatStream) -> AsyncGenerator[None]:
    """Have a reply end with a note when the body is cancelled."""
    try:
        yield
    except asyncio.CancelledError:
        await stream._end_as_stopped()
        raise
