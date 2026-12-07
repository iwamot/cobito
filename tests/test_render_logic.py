from __future__ import annotations

from itertools import product

from cobito._render_logic import (
    Append,
    FileOutput,
    TextDelta,
    ToolResult,
    plan_event,
    plan_finish,
)
from cobito._tools import Thinking, ToolUse

EVENTS = [
    Thinking(thinking_id="r1"),
    Thinking(thinking_id="r2"),
    Thinking(thinking_id=None),
    ToolUse(name="search", tool_use_id="t1"),
    ToolUse(name=None, tool_use_id="t1"),
    ToolUse(name="fetch", tool_use_id="t2"),
    ToolUse(name=None, tool_use_id=None),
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


def test_thinking_stays_open_through_a_repeat_and_closes_on_what_follows():
    thinking = Thinking(thinking_id="r1")

    assert plan_event(thinking, Thinking(thinking_id="r1")) == (thinking, [])
    # A result for some call says nothing about the thinking.
    assert plan_event(thinking, ToolResult(tool_use_id="r1", error=True)) == (
        thinking,
        [],
    )
    for after in [TextDelta("x"), ToolUse(name="search", tool_use_id="t1")]:
        _, appends = plan_event(thinking, after)
        assert ("r1", "complete") in _task_updates(appends[0]), after


def test_text_is_appended_as_it_came():
    texts = [a.markdown_text for a in _render([TextDelta("a"), TextDelta("b")])]

    assert texts == ["a", "b"]


def test_a_later_event_of_the_same_call_names_its_task():
    appends = _render(
        [ToolUse(name=None, tool_use_id="t1"), ToolUse(name="search", tool_use_id="t1")]
    )

    titles = [c["title"] for a in appends for c in a.chunks or [] if "title" in c]
    assert "Using a tool" in titles
    assert "Using search" in titles


def test_a_repeat_that_names_nothing_new_is_ignored():
    first = ToolUse(name="search", tool_use_id="t1")

    for repeat in [
        ToolUse(name="search", tool_use_id="t1"),
        ToolUse(name="other", tool_use_id="t1"),
        ToolUse(name=None, tool_use_id="t1"),
    ]:
        assert plan_event(first, repeat) == (first, [])


def test_two_calls_without_ids_are_not_renamed_into_each_other():
    unnamed = ToolUse(name=None, tool_use_id=None)

    assert plan_event(unnamed, ToolUse(name="search", tool_use_id=None)) == (
        unnamed,
        [],
    )


def test_a_result_for_another_call_leaves_the_task_showing():
    active = ToolUse(name="search", tool_use_id="t1")

    assert plan_event(active, ToolResult(tool_use_id="t2", error=False)) == (
        active,
        [],
    )
    assert plan_event(None, ToolResult(tool_use_id="t1", error=False)) == (None, [])


def test_a_failed_call_closes_as_an_error():
    appends = _render(
        [ToolUse(name="search", tool_use_id="t1"), ToolResult("t1", error=True)]
    )

    assert _task_updates(appends[-1]) == [("t1", "error")]


def test_nothing_to_close_closes_with_no_chunks():
    assert plan_finish(None) is None


def test_a_file_leaves_the_task_of_the_tool_that_made_it_showing():
    active = ToolUse(name="chart", tool_use_id="t1")

    assert plan_event(active, FileOutput(name="chart.png", data=b"png")) == (
        active,
        [],
    )
