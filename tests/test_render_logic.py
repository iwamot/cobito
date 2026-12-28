from __future__ import annotations

from itertools import product

from cobito._render_logic import (
    Append,
    FileOutput,
    TextDelta,
    ToolResult,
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
    FileOutput(name="chart.png", data=b"png"),
]


def _render(events) -> list[Append]:
    """Every append a reply of these events makes, its closing chunks last."""
    active = None
    appends: list[Append] = []
    for event in events:
        active, step = plan_event(active, event)
        appends.extend(step)
    closing = plan_finish(active)
    if closing is not None:
        appends.append(Append(chunks=closing))
    return appends


def _task_updates(append: Append) -> list[tuple[str, str]]:
    return [
        (chunk["id"], chunk["status"])
        for chunk in append.chunks or []
        if chunk["type"] == "task_update"
    ]


def test_every_task_that_opens_closes_once_and_text_never_runs_beside_one():
    for count in range(5):
        for events in product(EVENTS, repeat=count):
            open_task: str | None = None
            closed: set[str] = set()
            for append in _render(events):
                if append.markdown_text is not None:
                    assert open_task is None, events
                for task_id, status in _task_updates(append):
                    if status == "in_progress":
                        # A second in_progress for the open task only names it.
                        assert open_task in (None, task_id), events
                        open_task = task_id
                    else:
                        assert task_id == open_task, events
                        closed.add(task_id)
                        open_task = None
            assert open_task is None, events


def test_task_chunks_always_carry_the_plan_heading():
    for count in range(4):
        for events in product(EVENTS, repeat=count):
            for append in _render(events):
                if append.chunks is not None:
                    assert append.chunks[0] == {
                        "type": "plan_update",
                        "title": "Steps",
                    }


def test_thinking_shows_only_as_a_task_that_completes_when_the_model_moves_on():
    for count in range(5):
        for events in product(EVENTS, repeat=count):
            thinking = {
                "thinking" if e.thinking_id is None else e.thinking_id
                for e in events
                if isinstance(e, Thinking)
            }
            for append in _render(events):
                for chunk in append.chunks or []:
                    if chunk.get("id") in thinking:
                        assert chunk["title"] == "Thinking", events
                        assert chunk["status"] != "error", events


TASKS = [event for event in EVENTS if isinstance(event, ToolUse | Thinking)]


def test_text_and_files_reach_the_reply_or_leave_it_as_they_came():
    for count in range(4):
        for events in product(EVENTS, repeat=count):
            shown = [a.markdown_text for a in _render(events) if a.chunks is None]
            assert shown == [e.text for e in events if isinstance(e, TextDelta)]
            # A file goes beside the stream, so nothing shows it was there.
            assert _render(events) == _render(
                [e for e in events if not isinstance(e, FileOutput)]
            )


def test_a_task_closes_on_its_own_result_or_when_the_model_moves_on():
    for active, event in product([None, *TASKS], EVENTS):
        after, appends = plan_event(active, event)
        updates = [
            (chunk["title"], chunk["status"])
            for append in appends
            for chunk in append.chunks or []
            if chunk["type"] == "task_update"
        ]
        completed = [(_title(active), "complete")] if active else []
        same_call = (
            isinstance(active, ToolUse)
            and isinstance(event, ToolUse | ToolResult)
            and event.tool_use_id == active.tool_use_id
        )
        case = (active, event)

        if isinstance(event, FileOutput):
            assert (after, appends) == (active, []), case
        elif isinstance(event, TextDelta):
            assert (after, updates) == (None, completed), case
        elif isinstance(event, ToolResult):
            # A result for another call says nothing about the task showing.
            status = "error" if event.error else "complete"
            assert (after, updates) == (
                (None, [(_title(active), status)]) if same_call else (active, [])
            ), case
        elif same_call and not (event.tool_use_id and event.name and not active.name):
            # A repeat that names nothing new. Calls without IDs look the
            # same, so one is not renamed into the other.
            assert (after, appends) == (active, []), case
        elif same_call:
            assert (after, updates) == (event, [(_title(event), "in_progress")]), case
        elif event == active:
            assert (after, appends) == (active, []), case
        else:
            started = [(_title(event), "in_progress")]
            assert (after, updates) == (event, [*completed, *started]), case


def _title(task: object) -> str:
    if isinstance(task, ToolUse):
        return f"Using {task.name or 'a tool'}"
    return "Thinking"


def test_a_name_is_filled_in_once_and_only_for_a_call_known_by_its_id():
    calls = [
        ToolUse(name=name, tool_use_id=call)
        for name, call in product((None, "", "search", "fetch"), (None, "t1", "t2"))
    ]
    filled = [
        (active, event)
        for active, event in product(calls, repeat=2)
        if _fills_in_name(active=active, event=event)
    ]

    # Two IDs, two ways to have no name, and two names to take.
    assert len(filled) == 8
    for active, event in filled:
        assert active.tool_use_id == event.tool_use_id is not None
        assert not active.name
        assert event.name
        assert not _fills_in_name(active=event, event=event)
