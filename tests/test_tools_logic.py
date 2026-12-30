from __future__ import annotations

import pytest

from cobito._tools_logic import (
    Thinking,
    ToolUse,
    _task_chunk,
    build_tool_use_task_chunk,
    tool_chunks,
)


def _task(task_id: str, title: str, status: str) -> dict:
    return {"type": "task_update", "id": task_id, "title": title, "status": status}


@pytest.mark.parametrize(
    ("tool_use_id", "tool_name", "status", "expected"),
    [
        ("t1", "search", "in_progress", _task("t1", "Using search", "in_progress")),
        ("t1", "search", "complete", _task("t1", "Using search", "complete")),
        ("t1", "search", "error", _task("t1", "Using search", "error")),
        ("t2", None, "complete", _task("t2", "Using a tool", "complete")),
        (None, "fetch", "complete", _task("tool", "Using fetch", "complete")),
        ("", "", "complete", _task("tool", "Using a tool", "complete")),
        # Slack takes titles of up to 256 characters.
        ("t3", "x" * 250, "complete", _task("t3", "Using " + "x" * 250, "complete")),
        ("t3", "x" * 251, "complete", _task("t3", "Using " + "x" * 250, "complete")),
    ],
)
def test_build_tool_use_task_chunk(
    tool_use_id: str | None, tool_name: str | None, status: str, expected: dict
):
    chunk = build_tool_use_task_chunk(
        tool_use_id=tool_use_id, tool_name=tool_name, status=status
    )

    assert chunk == expected


SEARCH = ToolUse(name="search", tool_use_id="t1")
FETCH = ToolUse(name="fetch", tool_use_id=None)
THINKING = Thinking(thinking_id="r1")


@pytest.mark.parametrize(
    ("task", "status", "expected"),
    [
        (SEARCH, "in_progress", _task("t1", "Using search", "in_progress")),
        (FETCH, "error", _task("tool", "Using fetch", "error")),
        (THINKING, "in_progress", _task("r1", "Thinking", "in_progress")),
        (THINKING, "complete", _task("r1", "Thinking", "complete")),
        (Thinking(None), "complete", _task("thinking", "Thinking", "complete")),
    ],
)
def test_task_chunk(task: ToolUse | Thinking, status: str, expected: dict):
    assert _task_chunk(task, status) == expected


STEPS = {"type": "plan_update", "title": "Steps"}


@pytest.mark.parametrize(
    ("completed", "started", "error", "expected"),
    [
        # Nothing changed, nothing to show: no plan by itself.
        (None, None, False, []),
        (None, None, True, []),
        (None, SEARCH, False, [STEPS, _task("t1", "Using search", "in_progress")]),
        (SEARCH, None, False, [STEPS, _task("t1", "Using search", "complete")]),
        (SEARCH, None, True, [STEPS, _task("t1", "Using search", "error")]),
        (
            THINKING,
            SEARCH,
            False,
            [
                STEPS,
                _task("r1", "Thinking", "complete"),
                _task("t1", "Using search", "in_progress"),
            ],
        ),
        # Only the one that completed has failed.
        (
            SEARCH,
            FETCH,
            True,
            [
                STEPS,
                _task("t1", "Using search", "error"),
                _task("tool", "Using fetch", "in_progress"),
            ],
        ),
    ],
)
def test_tool_chunks(
    completed: ToolUse | Thinking | None,
    started: ToolUse | Thinking | None,
    error: bool,
    expected: list[dict],
):
    assert tool_chunks(completed=completed, started=started, error=error) == expected
