from __future__ import annotations

from itertools import product

from cobito._render_logic import (
    Append,
    FileOutput,
    LeftOut,
    TextDelta,
    ToolResult,
    Upload,
    _fills_in_name,
    plan_event,
    plan_finish,
)
from cobito._tools_logic import Thinking, ToolUse

EVENTS = [
    Thinking(thinking_id="r1"),
    Thinking(thinking_id="r2"),
    Thinking(thinking_id=None),
    ToolUse(name="search", tool_use_id="t1"),
    ToolUse(name=None, tool_use_id="t1"),
    ToolUse(name="other", tool_use_id="t1"),
    ToolUse(name="fetch", tool_use_id="t2"),
    ToolUse(name=None, tool_use_id=None),
    ToolUse(name="search", tool_use_id=None),
    ToolResult(tool_use_id="t1", error=False),
    ToolResult(tool_use_id="t1", error=True),
    ToolResult(tool_use_id="t2", error=False),
    ToolResult(tool_use_id=None, error=False),
    TextDelta(text="x"),
]


def _task_updates(append: Append) -> list[tuple[str, str]]:
    return [
        (chunk["id"], chunk["status"])
        for chunk in append.chunks or []
        if chunk["type"] == "task_update"
    ]


TASKS = [event for event in EVENTS if isinstance(event, ToolUse | Thinking)]


def _id(task: ToolUse | Thinking | None) -> str | None:
    if isinstance(task, ToolUse):
        return task.tool_use_id or "tool"
    return (task.thinking_id or "thinking") if task else None


def test_one_task_shows_at_a_time_and_text_with_none():
    for active, event in product((None, *TASKS), EVENTS):
        after, shows = plan_event(active, event)
        showing = _id(active)
        for show in shows:
            assert isinstance(show, Append)
            if show.markdown_text is not None:
                assert showing is None, (active, event)
            for task_id, status in _task_updates(show):
                # Only the one that shows is closed, before another opens; one
                # that opens again is only named.
                assert showing in (None, task_id), (active, event)
                showing = task_id if status == "in_progress" else None
        assert showing == _id(after), (active, event)
        written = [
            show.markdown_text
            for show in shows
            if isinstance(show, Append) and show.markdown_text is not None
        ]
        assert written == ([event.text] if isinstance(event, TextDelta) else [])


def test_an_event_changes_the_task_showing_and_no_other():
    search = ToolUse(name="search", tool_use_id="t1")
    fetch = ToolUse(name="fetch", tool_use_id="t2")
    unnamed = ToolUse(name=None, tool_use_id="t1")
    no_id = ToolUse(name=None, tool_use_id=None)
    thinking = Thinking(thinking_id="r1")
    # The task showing, the event, the task after it, and the updates shown.
    for active, event, after, updates in (
        (None, search, search, ["Using search: in_progress"]),
        (None, thinking, thinking, ["Thinking: in_progress"]),
        (search, fetch, fetch, ["Using search: complete", "Using fetch: in_progress"]),
        (thinking, search, search, ["Thinking: complete", "Using search: in_progress"]),
        (search, TextDelta("x"), None, ["Using search: complete"]),
        (None, TextDelta("x"), None, []),
        (search, ToolResult("t1", error=False), None, ["Using search: complete"]),
        (search, ToolResult("t1", error=True), None, ["Using search: error"]),
        # The result of another call says nothing of this one.
        (search, ToolResult("t2", error=False), search, []),
        (thinking, ToolResult("t1", error=False), thinking, []),
        # Nor does one without an ID say anything of thinking without one.
        (Thinking(None), ToolResult(None, error=True), Thinking(None), []),
        (
            thinking,
            Thinking("r2"),
            Thinking("r2"),
            ["Thinking: complete", "Thinking: in_progress"],
        ),
        # The same again, with a name this time or with nothing new.
        (unnamed, search, search, ["Using search: in_progress"]),
        (search, unnamed, search, []),
        (thinking, thinking, thinking, []),
        # Calls without IDs look the same, so one is not renamed into the other.
        (no_id, ToolUse(name="fetch", tool_use_id=None), no_id, []),
    ):
        then, shows = plan_event(active, event)
        shown = [
            f"{chunk['title']}: {chunk['status']}"
            for show in shows
            if isinstance(show, Append)
            for chunk in show.chunks or []
            if chunk["type"] == "task_update"
        ]
        assert (then, shown) == (after, updates), (active, event)


def test_a_file_goes_beside_the_reply_and_an_empty_one_is_left_out():
    for active in (None, *TASKS):
        file = FileOutput(name="a.csv", data=b"1,2")
        assert plan_event(active, file) == (active, [Upload("a.csv", b"1,2")])
        after, [left_out] = plan_event(active, FileOutput(name="b.csv", data=b""))
        assert after == active
        assert isinstance(left_out, LeftOut)
        assert "b.csv" in left_out.reason


def _title(task: object) -> str:
    if isinstance(task, ToolUse):
        return f"Using {task.name or 'a tool'}"
    return "Thinking"


def test_a_name_is_filled_in_once_and_only_for_a_call_known_by_its_id():
    # The name showing, the call's ID, the name that comes, and whether it is new.
    for showing, call, comes, fills in (
        (None, "t1", "search", True),
        ("", "t1", "search", True),
        # Calls without an ID look the same, and need not be.
        (None, None, "search", False),
        (None, "t1", None, False),
        (None, "t1", "", False),
        ("search", "t1", "search", False),
        ("search", "t1", "fetch", False),
        ("search", "t1", None, False),
    ):
        active = ToolUse(name=showing, tool_use_id=call)
        event = ToolUse(name=comes, tool_use_id=call)
        assert _fills_in_name(active=active, event=event) == fills, (active, event)
        # Another call's name is not this one's.
        other = ToolUse(name=comes, tool_use_id="t2")
        assert not _fills_in_name(active=active, event=other)


def test_the_task_still_showing_is_complete_when_the_reply_ends():
    assert plan_finish(None) is None
    for task in TASKS:
        closing = plan_finish(task)
        assert closing is not None
        [(_, status)] = _task_updates(Append(chunks=closing))
        assert status == "complete"
        assert [c["title"] for c in closing if "status" in c] == [_title(task)]
