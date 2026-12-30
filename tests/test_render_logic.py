from __future__ import annotations

import pytest

from cobito._render_logic import (
    Append,
    FileOutput,
    LeftOut,
    ReplyEvent,
    Show,
    Task,
    TextDelta,
    ToolResult,
    Upload,
    _fills_in_name,
    plan_event,
    plan_finish,
)
from cobito._tools_logic import Thinking, ToolUse


def _task(task_id: str, title: str, status: str) -> dict:
    return {"type": "task_update", "id": task_id, "title": title, "status": status}


STEPS = {"type": "plan_update", "title": "Steps"}
SEARCH = ToolUse(name="search", tool_use_id="t1")
UNNAMED = ToolUse(name=None, tool_use_id="t1")
FETCH = ToolUse(name="fetch", tool_use_id="t2")
NO_ID = ToolUse(name=None, tool_use_id=None)
THINKING = Thinking(thinking_id="r1")
AGAIN = Thinking(thinking_id="r2")
SEARCH_STARTED = _task("t1", "Using search", "in_progress")
SEARCH_DONE = _task("t1", "Using search", "complete")
SEARCH_FAILED = _task("t1", "Using search", "error")
FETCH_STARTED = _task("t2", "Using fetch", "in_progress")
NO_ID_DONE = _task("tool", "Using a tool", "complete")
THINKING_STARTED = _task("r1", "Thinking", "in_progress")
THINKING_DONE = _task("r1", "Thinking", "complete")
AGAIN_STARTED = _task("r2", "Thinking", "in_progress")


@pytest.mark.parametrize(
    ("active", "event", "expected"),
    [
        # A task starts, and closes the one that showed.
        (None, SEARCH, (SEARCH, [Append(chunks=[STEPS, SEARCH_STARTED])])),
        (None, THINKING, (THINKING, [Append(chunks=[STEPS, THINKING_STARTED])])),
        (
            SEARCH,
            FETCH,
            (FETCH, [Append(chunks=[STEPS, SEARCH_DONE, FETCH_STARTED])]),
        ),
        (
            THINKING,
            SEARCH,
            (SEARCH, [Append(chunks=[STEPS, THINKING_DONE, SEARCH_STARTED])]),
        ),
        (
            SEARCH,
            THINKING,
            (THINKING, [Append(chunks=[STEPS, SEARCH_DONE, THINKING_STARTED])]),
        ),
        (
            THINKING,
            AGAIN,
            (AGAIN, [Append(chunks=[STEPS, THINKING_DONE, AGAIN_STARTED])]),
        ),
        # The same again shows already.
        (THINKING, THINKING, (THINKING, [])),
        (Thinking(None), Thinking(None), (Thinking(None), [])),
        (SEARCH, SEARCH, (SEARCH, [])),
        (SEARCH, UNNAMED, (SEARCH, [])),
        (SEARCH, ToolUse(name="other", tool_use_id="t1"), (SEARCH, [])),
        # But for a name that comes only now.
        (UNNAMED, SEARCH, (SEARCH, [Append(chunks=[STEPS, SEARCH_STARTED])])),
        # Calls without IDs look the same, so one is not renamed into the other.
        (NO_ID, ToolUse(name="fetch", tool_use_id=None), (NO_ID, [])),
        # The call ends.
        (
            SEARCH,
            ToolResult("t1", error=False),
            (None, [Append(chunks=[STEPS, SEARCH_DONE])]),
        ),
        (
            SEARCH,
            ToolResult("t1", error=True),
            (None, [Append(chunks=[STEPS, SEARCH_FAILED])]),
        ),
        (
            NO_ID,
            ToolResult(None, error=False),
            (None, [Append(chunks=[STEPS, NO_ID_DONE])]),
        ),
        # The result of another call says nothing of this one.
        (SEARCH, ToolResult("t2", error=False), (SEARCH, [])),
        (SEARCH, ToolResult(None, error=False), (SEARCH, [])),
        (THINKING, ToolResult("t1", error=False), (THINKING, [])),
        (Thinking(None), ToolResult(None, error=True), (Thinking(None), [])),
        (None, ToolResult("t1", error=False), (None, [])),
        # Text goes after the task it closes.
        (None, TextDelta("x"), (None, [Append(markdown_text="x")])),
        (
            SEARCH,
            TextDelta("x"),
            (None, [Append(chunks=[STEPS, SEARCH_DONE]), Append(markdown_text="x")]),
        ),
        (
            THINKING,
            TextDelta("x"),
            (None, [Append(chunks=[STEPS, THINKING_DONE]), Append(markdown_text="x")]),
        ),
        # A file goes beside the reply, and an empty one nowhere.
        (None, FileOutput("a.csv", b"1,2"), (None, [Upload("a.csv", b"1,2")])),
        (SEARCH, FileOutput("a.csv", b"1,2"), (SEARCH, [Upload("a.csv", b"1,2")])),
        (THINKING, FileOutput("a.csv", b"1"), (THINKING, [Upload("a.csv", b"1")])),
        (
            SEARCH,
            FileOutput("b.csv", b""),
            (SEARCH, [LeftOut("Skipped an empty file (name: b.csv)")]),
        ),
    ],
)
def test_plan_event(
    active: Task | None, event: ReplyEvent, expected: tuple[Task | None, list[Show]]
):
    assert plan_event(active, event) == expected


@pytest.mark.parametrize(
    ("active", "expected"),
    [
        (None, None),
        (SEARCH, [STEPS, SEARCH_DONE]),
        (THINKING, [STEPS, THINKING_DONE]),
        (NO_ID, [STEPS, NO_ID_DONE]),
        (Thinking(None), [STEPS, _task("thinking", "Thinking", "complete")]),
    ],
)
def test_plan_finish(active: Task | None, expected: list[dict] | None):
    assert plan_finish(active) == expected


@pytest.mark.parametrize(
    ("active", "event", "expected"),
    [
        (UNNAMED, SEARCH, True),
        (ToolUse(name="", tool_use_id="t1"), SEARCH, True),
        # Another call's name is not this one's.
        (UNNAMED, FETCH, False),
        # Calls without an ID look the same, and need not be.
        (NO_ID, ToolUse(name="search", tool_use_id=None), False),
        # There is no name in it.
        (UNNAMED, UNNAMED, False),
        (UNNAMED, ToolUse(name="", tool_use_id="t1"), False),
        # The task has one already.
        (SEARCH, SEARCH, False),
        (SEARCH, ToolUse(name="fetch", tool_use_id="t1"), False),
        (SEARCH, UNNAMED, False),
    ],
)
def test_fills_in_name(active: ToolUse, event: ToolUse, expected: bool):
    assert _fills_in_name(active=active, event=event) is expected
