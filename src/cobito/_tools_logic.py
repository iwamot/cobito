"""Pure helpers for showing a reply's progress in its stream.

Each tool call, and each stretch of the model thinking, is a task in the
reply's plan, updated in place as it starts and finishes, under a heading
the app sets itself.
"""

from __future__ import annotations

from dataclasses import dataclass

# Slack's task_update chunks cap title/details at 256 characters.
TASK_CHUNK_TITLE_MAX_LENGTH = 256

# The heading over the tasks. Left unset, Slack writes its own, in a
# language that follows neither the asking user's locale nor the
# workspace's.
PLAN_TITLE = "Steps"


@dataclass(frozen=True)
class ToolUse:
    """A tool being called, for a "using tool" indicator."""

    name: str | None
    tool_use_id: str | None


@dataclass(frozen=True)
class Thinking:
    """
    The model thinking before it writes or calls a tool.

    Only that it thinks shows, never what: the reasoning may repeat the
    system prompt, and some models do not return it at all.
    """

    thinking_id: str | None


def build_tool_use_task_chunk(
    *, tool_use_id: str | None, tool_name: str | None, status: str
) -> dict:
    """
    Build a task_update chunk showing a tool invocation in the reply timeline.

    Args:
        tool_use_id (str | None): The tool call's ID, used as the task ID so
            a later status change updates the same task.
        tool_name (str | None): The tool name, if the call carried one.
        status (str): The task status (in_progress / complete / error).

    Returns:
        dict: A chat.appendStream / chat.stopStream `chunks` entry.
    """
    title = f"Using {tool_name}" if tool_name else "Using a tool"
    return {
        "type": "task_update",
        "id": tool_use_id or "tool",
        "title": title[:TASK_CHUNK_TITLE_MAX_LENGTH],
        "status": status,
    }


def _task_chunk(task: ToolUse | Thinking, status: str) -> dict:
    """Build the task_update chunk for a tool call or a stretch of thinking."""
    if isinstance(task, Thinking):
        return {
            "type": "task_update",
            "id": task.thinking_id or "thinking",
            "title": "Thinking",
            "status": status,
        }
    return build_tool_use_task_chunk(
        tool_use_id=task.tool_use_id, tool_name=task.name, status=status
    )


def tool_chunks(
    *,
    completed: ToolUse | Thinking | None = None,
    started: ToolUse | Thinking | None = None,
    error: bool = False,
) -> list[dict]:
    """
    Build the chunks for a change in which task is running.

    Any change carries the plan's title with it, so a message a rollover
    opens mid-reply gets the title on its first task too.

    Args:
        completed (ToolUse | Thinking | None): The task that just finished,
            if one did.
        started (ToolUse | Thinking | None): The task that just started, if
            one did.
        error (bool): Whether the completed task failed.

    Returns:
        list[dict]: The chunks, empty when nothing changed: the plan's
            title, then at most one to close the completed task and one to
            open the next.
    """
    chunks: list[dict] = []
    if completed is not None:
        chunks.append(_task_chunk(completed, "error" if error else "complete"))
    if started is not None:
        chunks.append(_task_chunk(started, "in_progress"))
    if not chunks:
        return []
    return [{"type": "plan_update", "title": PLAN_TITLE}, *chunks]
