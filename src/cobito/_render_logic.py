"""Pure logic for turning a reply's events into what its stream is given.

A reply arrives as events: text as it is written, each tool call as it
starts and as it ends, and the model starting to think. Each tool call
shows as a task in the reply, in progress while it runs and complete (or
failed) once it ends. Thinking shows as a task too, complete once the
model writes or calls a tool. Text closes whatever task was still showing,
since the model has moved on. Deciding what to append is pure;
`cobito.ReplyRenderer` appends it.
"""

from __future__ import annotations

from dataclasses import dataclass

from cobito._tools_logic import Thinking, ToolUse, tool_chunks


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


ReplyEvent = TextDelta | ToolUse | Thinking | ToolResult | FileOutput

# What shows in progress: a tool call, or the model thinking.
Task = ToolUse | Thinking


@dataclass(frozen=True)
class Append:
    """One append to the reply's stream: Markdown, or task chunks."""

    markdown_text: str | None = None
    chunks: list[dict] | None = None


@dataclass(frozen=True)
class Upload:
    """A file to upload beside the reply."""

    name: str
    data: bytes


@dataclass(frozen=True)
class LeftOut:
    """Something of the reply that is not shown, and why, for the log."""

    reason: str


Show = Append | Upload | LeftOut


def plan_event(
    active: Task | None, event: ReplyEvent
) -> tuple[Task | None, list[Show]]:
    """
    Say how a reply event is shown, and which task shows after it.

    A file goes beside the reply and leaves its task showing. An empty one is
    left out: Slack refuses an empty upload (observed by hand in the Slack UI;
    the API documentation says nothing about it), and the failure would cost
    the whole reply. The reason is for whoever made the file, the only one who
    can fix it.

    Args:
        active (Task | None): The task showing, if any.
        event (ReplyEvent): The event that just arrived.

    Returns:
        tuple[Task | None, list[Show]]: The task showing afterwards, and what
            to show, in order.
    """
    if isinstance(event, FileOutput):
        if not event.data:
            return active, [LeftOut(f"Skipped an empty file (name: {event.name})")]
        return active, [Upload(event.name, event.data)]
    if isinstance(event, Thinking):
        if event == active:
            # The same stretch of thinking again: it is already showing.
            return active, []
        return event, [Append(chunks=tool_chunks(completed=active, started=event))]
    if isinstance(event, ToolUse):
        if isinstance(active, ToolUse) and event.tool_use_id == active.tool_use_id:
            # The same call again: some models name the tool in a later
            # event of the call, so the task takes the name then.
            if _fills_in_name(active=active, event=event):
                return event, [Append(chunks=tool_chunks(started=event))]
            return active, []
        return event, [Append(chunks=tool_chunks(completed=active, started=event))]
    if isinstance(event, ToolResult):
        if isinstance(active, ToolUse) and event.tool_use_id == active.tool_use_id:
            return None, [
                Append(chunks=tool_chunks(completed=active, error=event.error))
            ]
        return active, []
    closing = [Append(chunks=tool_chunks(completed=active))] if active else []
    return None, [*closing, Append(markdown_text=event.text)]


def plan_finish(active: Task | None) -> list[dict] | None:
    """
    Say what chunks the reply closes with.

    Args:
        active (Task | None): The task still showing, if any.

    Returns:
        list[dict] | None: The chunks completing that task, or None.
    """
    return tool_chunks(completed=active) if active is not None else None


def _fills_in_name(*, active: ToolUse, event: ToolUse) -> bool:
    """
    Tell whether an event of the same call names the tool the first one did not.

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
