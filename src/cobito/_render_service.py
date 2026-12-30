"""Showing a reply's events in its stream."""

from __future__ import annotations

import logging

from cobito._render_logic import (
    Append,
    LeftOut,
    ReplyEvent,
    Show,
    Task,
    Upload,
    plan_event,
    plan_finish,
)
from cobito._stream_service import RotatingChatStream

logger = logging.getLogger(__name__)


class ReplyRenderer:
    """Streams a reply's events into a `RotatingChatStream`.

    Text is appended as Markdown, and each tool call shows as a task, in
    progress while it runs and complete (or failed) once it ends. Thinking
    shows as a task until the model writes or calls a tool. A file is
    uploaded into the thread as it arrives. An app whose events include kinds
    of its own handles those itself and hands the rest here.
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
        self._active, shows = plan_event(self._active, event)
        for show in shows:
            await self._show(show)

    async def _show(self, show: Show) -> None:
        """Have the stream show one thing."""
        match show:
            case Append():
                await self._streamer.append(
                    markdown_text=show.markdown_text, chunks=show.chunks
                )
            case Upload():
                await self._streamer.upload_file(name=show.name, data=show.data)
            case LeftOut():
                logger.warning(show.reason)

    async def finish(self, *, metadata: dict | None = None) -> None:
        """
        Close the reply, completing the task of any tool still showing.

        A reply whose events stopped with an exception is not finished here;
        `streamed_reply` ends it with a note.

        Args:
            metadata (dict | None): Message metadata for the reply's last
                message.

        Returns:
            None
        """
        await self._streamer.stop(chunks=plan_finish(self._active), metadata=metadata)
