"""Pure logic for turning a reply's events into what its stream is given.

A reply arrives as events: text as it is written, and each tool call as it
starts and as it ends. Each tool call shows as a task in the reply, in
progress while it runs and complete (or failed) once it ends; text closes
whatever tool was still showing, since the model has moved on. Deciding
what to append is pure; `cobito.ReplyRenderer` appends it.
"""

from __future__ import annotations

from dataclasses import dataclass

from cobito._tools import ToolUse, tool_chunks


@dataclass(frozen=True)
class TextDelta:
    """A piece of reply text, as it streams."""

    text: str


@dataclass(frozen=True)
class ToolResult:
    """A tool call that finished, or was rejected (`error`), for closing its task."""

    tool_use_id: str | None
    error: bool


@dataclass(frozen=True)
class FileOutput:
    """A file the reply hands the person, uploaded into the thread."""

    name: str
    data: bytes


ReplyEvent = TextDelta | ToolUse | ToolResult | FileOutput


@dataclass(frozen=True)
class Append:
    """One append to the reply's stream: Markdown, or task chunks."""

    markdown_text: str | None = None
    chunks: list[dict] | None = None


def plan_event(
    active: ToolUse | None, event: ReplyEvent
) -> tuple[ToolUse | None, list[Append]]:
    """
    Say what a reply event appends, and which tool shows after it.

    Args:
        active (ToolUse | None): The tool whose task is showing, if any.
        event (ReplyEvent): The event that just arrived.

    Returns:
        tuple[ToolUse | None, list[Append]]: The tool showing afterwards,
            and the appends to make, in order.
    """
    if isinstance(event, ToolUse):
        if active is not None and event.tool_use_id == active.tool_use_id:
            # The same call again: some models name the tool in a later
            # event of the call, so the task takes the name then.
            if _fills_in_name(active=active, event=event):
                return event, [Append(chunks=tool_chunks(started=event))]
            return active, []
        return event, [Append(chunks=tool_chunks(completed=active, started=event))]
    if isinstance(event, ToolResult):
        if active is not None and event.tool_use_id == active.tool_use_id:
            return None, [
                Append(chunks=tool_chunks(completed=active, error=event.error))
            ]
        return active, []
    if isinstance(event, FileOutput):
        # Uploaded beside the stream rather than into it, so the task of the
        # tool that made the file stays as it is.
        return active, []
    appends = [Append(chunks=tool_chunks(completed=active))] if active else []
    return None, [*appends, Append(markdown_text=event.text)]


def plan_finish(active: ToolUse | None) -> list[dict] | None:
    """
    Say what chunks the reply closes with.

    Args:
        active (ToolUse | None): The tool whose task is still showing, if any.

    Returns:
        list[dict] | None: The chunks completing that task, or None.
    """
    return tool_chunks(completed=active) if active is not None else None


def _fills_in_name(*, active: ToolUse, event: ToolUse) -> bool:
    """
    Tell whether a repeated tool event names the tool the first one did not.

    The id has to be known for that: `tool_use_id` is optional, and two calls
    that never carried one compare equal to each other — without the check,
    an unnamed second tool would rename the first one's task.
    """
    return (
        event.tool_use_id is not None
        and event.tool_use_id == active.tool_use_id
        and bool(event.name)
        and not active.name
    )
