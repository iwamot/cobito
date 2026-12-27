"""What a renderer hands its reply's stream when the stream fails.

Each test is of one method of `ReplyRenderer`; the stream's own methods are
replaced, so that nothing reaches Slack.
"""

from __future__ import annotations

import pytest
from footfault import Failure, Patch, Result, check, run
from slack_sdk.web.async_client import AsyncWebClient

from cobito import (
    FileOutput,
    ReplyEvent,
    ReplyRenderer,
    RotatingChatStream,
    TextDelta,
    ToolResult,
    ToolUse,
)

LOST = Failure(TimeoutError())


async def nothing(**_: object) -> None:
    return None


def stream() -> RotatingChatStream:
    return RotatingChatStream(
        AsyncWebClient(),
        channel="C0AAA0001",
        thread_ts="1700000000.000100",
        recipient_team_id="T0AAA0001",
        recipient_user_id=None,
        buffer_size=1,
    )


def shown(result: Result) -> list[object]:
    """What the stream was given, in order: text, a task's status, or a file."""
    given: list[object] = []
    for call in result.calls():
        chunks = call.kwargs.get("chunks")
        if isinstance(chunks, list):
            given += [c["status"] for c in chunks if c["type"] == "task_update"]
        else:
            given.append(call.kwargs.get("markdown_text") or call.kwargs["name"])
    return given


SEARCH = ToolUse(name="search", tool_use_id="t1")
CASES: list[tuple[list[ReplyEvent], ReplyEvent, list[str]]] = [
    ([], TextDelta("Let me look."), ["Let me look."]),
    ([], SEARCH, ["in_progress"]),
    ([], FileOutput(name="report.txt", data=b"data"), ["report.txt"]),
    ([SEARCH], ToolResult(tool_use_id="t1", error=False), ["complete"]),
    # Text ends the task still showing.
    ([SEARCH], TextDelta("Done."), ["complete", "Done."]),
]


@pytest.mark.parametrize(("before", "event", "whole"), CASES)
def test_an_event_is_shown_in_order_up_to_what_the_stream_fails(
    before: list[ReplyEvent], event: ReplyEvent, whole: list[str]
):
    streamer = stream()

    async def after_those_before() -> list[object]:
        renderer = ReplyRenderer(streamer)
        for earlier in before:
            await renderer.handle(earlier)
        return [renderer, event]

    runs = run(
        ReplyRenderer.handle,
        args=after_those_before,
        patches=[
            Patch(streamer.append, fake=nothing, failures=[LOST]),
            Patch(streamer.upload_file, fake=nothing, failures=[LOST]),
        ],
    )
    assert shown(next(runs)) == whole

    def the_failure_is_raised_and_nothing_is_shown_after_it(result: Result) -> None:
        assert result.raised is LOST.effect
        given = shown(result)
        assert given == whole[: len(given)]
        assert result.calls()[-1].failure is LOST

    check(runs, the_failure_is_raised_and_nothing_is_shown_after_it)


def test_finishing_completes_the_task_still_showing_or_raises():
    streamer = stream()
    metadata = {"event_type": "app_history", "event_payload": {}}

    async def a_task_showing() -> list[ReplyRenderer]:
        renderer = ReplyRenderer(streamer)
        await renderer.handle(SEARCH)
        return [renderer]

    runs = run(
        ReplyRenderer.finish,
        args=a_task_showing,
        kwargs={"metadata": metadata},
        patches=[
            Patch(streamer.append, fake=nothing),
            Patch(streamer.stop, fake=nothing, failures=[LOST]),
        ],
    )
    happy = next(runs)
    assert shown(happy) == ["complete"]
    assert happy.calls(to=streamer.stop)[0].kwargs["metadata"] == metadata

    def the_failure_is_raised_after_one_try(result: Result) -> None:
        assert result.raised is LOST.effect
        assert len(result.calls(to=streamer.stop)) == 1

    check(runs, the_failure_is_raised_after_one_try)
