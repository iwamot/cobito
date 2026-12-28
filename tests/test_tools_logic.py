from __future__ import annotations

from itertools import product

from cobito._tools_logic import (
    Thinking,
    ToolUse,
    _task_chunk,
    build_tool_use_task_chunk,
    tool_chunks,
)

# Tasks, with the ID and the title each shows under.
TASKS: list[tuple[ToolUse | Thinking | None, str, str]] = [
    (None, "", ""),
    (ToolUse(name="search", tool_use_id="t1"), "t1", "Using search"),
    (ToolUse(name=None, tool_use_id="t2"), "t2", "Using a tool"),
    (ToolUse(name="", tool_use_id=""), "tool", "Using a tool"),
    (ToolUse(name="fetch", tool_use_id=None), "tool", "Using fetch"),
    # Slack takes titles of up to 256 characters.
    (ToolUse(name="x" * 250, tool_use_id="t3"), "t3", "Using " + "x" * 250),
    (ToolUse(name="x" * 251, tool_use_id="t3"), "t3", "Using " + "x" * 250),
    (Thinking(thinking_id="r1"), "r1", "Thinking"),
    (Thinking(thinking_id=None), "thinking", "Thinking"),
]


def test_a_change_closes_what_completed_then_opens_what_started_under_the_plan():
    for (completed, *closed), (started, *opened), error in product(
        TASKS, TASKS, (False, True)
    ):
        chunks = tool_chunks(completed=completed, started=started, error=error)

        shown = [
            *([[*closed, "error" if error else "complete"]] if completed else []),
            *([[*opened, "in_progress"]] if started else []),
        ]
        # Nothing changed, nothing to show: no plan by itself.
        assert bool(chunks) == bool(shown)
        assert chunks[:1] == [{"type": "plan_update", "title": "Steps"}][: len(shown)]
        assert [[c["id"], c["title"], c["status"]] for c in chunks[1:]] == shown
        assert all(c["type"] == "task_update" for c in chunks[1:])


def test_a_task_is_shown_the_same_in_every_status_but_for_that():
    for (task, shown_id, title), status in product(
        TASKS, ("in_progress", "complete", "error")
    ):
        if task is None:
            continue
        chunk = {
            "type": "task_update",
            "id": shown_id,
            "title": title,
            "status": status,
        }
        assert _task_chunk(task, status) == chunk
        if isinstance(task, ToolUse):
            made = build_tool_use_task_chunk(
                tool_use_id=task.tool_use_id, tool_name=task.name, status=status
            )
            assert made == chunk
