"""What a renderer hands its reply's stream when the stream fails.

Each test is of one method of `ReplyRenderer`; the stream's own methods are
replaced, so that nothing reaches Slack.
"""

from __future__ import annotations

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

EVENTS: list[ReplyEvent] = [
    TextDelta("Let me look."),
    ToolUse(name="search", tool_use_id="t1"),
    FileOutput(name="report.txt", data=b"data"),
    ToolResult(tool_use_id="t1", error=False),
    TextDelta("Done."),
]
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


def test_events_are_shown_in_order_up_to_the_one_the_stream_fails():
    streamer = stream()

    async def handle() -> bool:
        renderer = ReplyRenderer(streamer)
        for event in EVENTS:
            try:
                await renderer.handle(event)
            except TimeoutError:
                return False
        return True

    runs = run(
        handle,
        [
            Patch(streamer.append, fake=nothing, failures=[LOST]),
            Patch(streamer.upload_file, fake=nothing, failures=[LOST]),
        ],
    )
    happy = next(runs)
    assert happy.return_value is True
    whole = ["Let me look.", "in_progress", "report.txt", "complete", "Done."]
    assert shown(happy) == whole

    def the_failure_is_raised_and_nothing_is_shown_after_it(result: Result) -> None:
        assert result.return_value is False
        given = shown(result)
        assert given == whole[: len(given)]
        assert result.calls()[-1].failure is LOST

    check(runs, the_failure_is_raised_and_nothing_is_shown_after_it)


def test_finishing_completes_the_task_still_showing_or_raises():
    streamer = stream()
    metadata = {"event_type": "app_history", "event_payload": {}}

    async def finish() -> bool:
        renderer = ReplyRenderer(streamer)
        await renderer.handle(EVENTS[1])
        try:
            await renderer.finish(metadata=metadata)
        except TimeoutError:
            return False
        return True

    runs = run(
        finish,
        [
            Patch(streamer.append, fake=nothing),
            Patch(streamer.stop, fake=nothing, failures=[LOST]),
        ],
    )
    happy = next(runs)
    assert happy.return_value is True
    assert shown(happy) == ["in_progress", "complete"]
    assert happy.calls(to=streamer.stop)[0].kwargs["metadata"] == metadata

    def the_failure_is_raised_after_one_try(result: Result) -> None:
        assert result.return_value is False
        assert len(result.calls(to=streamer.stop)) == 1

    check(runs, the_failure_is_raised_after_one_try)
