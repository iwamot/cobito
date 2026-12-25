"""What shutting down leaves when closing a reply fails.

Three replies are streaming in one thread when the app shuts down:
`close_open_streams` closes each where it stands, saying so, and the
coroutines writing them go on to append and stop as they would. Slack is the
fake of `test_reply_failures`, and each run fails one close, in every way
Slack can fail it.

Each reply Slack lets close ends with the shutdown note, whichever one Slack
refused; the one refused is left as it was. Shutting down does not raise,
leaves no reply on the list of those still open, and what the writers send
afterwards reaches no message.
"""

from __future__ import annotations

import asyncio

from footfault import Boundary, Case, cases, check
from slack_sdk.web.async_slack_response import AsyncSlackResponse
from test_reply_failures import (
    ANY_CALL,
    CHANNEL,
    FULL,
    PARAGRAPH,
    THREAD,
    FakeSlack,
    starts_over,
)

from cobito import SHUTDOWN_TEXT, RotatingChatStream, close_open_streams
from cobito._stream import _open_streams

REPLIES = 3


def test_one_close_that_fails_leaves_the_other_replies_closed_with_the_note():
    slack = FakeSlack()

    async def shut_down() -> None:
        streams = [
            RotatingChatStream(
                slack,
                channel=CHANNEL,
                thread_ts=THREAD,
                recipient_team_id="T0AAA0001",
                recipient_user_id=None,
                buffer_size=1,
            )
            for _ in range(REPLIES)
        ]
        for n, stream in enumerate(streams):
            await stream.append(markdown_text=f"Part {n}.")
        await close_open_streams()
        # The writers carry on, unaware the replies are over.
        for stream in streams:
            await stream.append(markdown_text=" More.")
            await stream.stop(markdown_text=" Done.")

    runs = cases(
        shut_down,
        [Boundary(slack, "chat_stopStream", failures=[*ANY_CALL, FULL])],
        before=starts_over(slack),
    )
    happy = next(runs)
    assert happy.result is None
    closed = dict(slack.streams)
    assert len(closed) == REPLIES
    assert all(SHUTDOWN_TEXT in text for text in closed.values())
    assert not any("More." in text or "Done." in text for text in closed.values())
    assert not slack.posts
    assert not slack.open
    assert not _open_streams

    def refused(case: Case[None]) -> str:
        [ts] = [str(call.kwargs["ts"]) for call in case.failed_calls]
        return ts

    def shutting_down_does_not_raise(case: Case[None]):
        assert case.result is None

    def no_reply_is_left_on_the_list_of_those_still_open(case: Case[None]):
        assert not _open_streams

    def only_the_reply_slack_refused_is_left_open_as_it_was(case: Case[None]):
        assert slack.open == {refused(case)}
        assert SHUTDOWN_TEXT not in slack.streams[refused(case)]

    def the_others_are_closed_with_the_note_as_when_nothing_fails(case: Case[None]):
        ts = refused(case)
        assert slack.streams == {**closed, ts: slack.streams[ts]}

    def nothing_is_posted(case: Case[None]):
        assert not slack.posts

    checked = check(
        runs,
        shutting_down_does_not_raise,
        no_reply_is_left_on_the_list_of_those_still_open,
        only_the_reply_slack_refused_is_left_open_as_it_was,
        the_others_are_closed_with_the_note_as_when_nothing_fails,
        nothing_is_posted,
    )
    assert checked == REPLIES * (len(ANY_CALL) + 1)


def test_a_shutdown_while_a_long_reply_moves_on_opens_no_second_message():
    class Stopping(FakeSlack):
        """The app shuts down as the reply finishes its first message."""

        async def chat_stopStream(self, **kwargs: object) -> AsyncSlackResponse:
            answer = await super().chat_stopStream(**kwargs)
            await close_open_streams()
            return answer

    slack = Stopping()

    async def reply() -> None:
        streamer = RotatingChatStream(
            slack,
            channel=CHANNEL,
            thread_ts=THREAD,
            recipient_team_id="T0AAA0001",
            recipient_user_id=None,
            buffer_size=1,
        )
        await streamer.append(markdown_text=PARAGRAPH * 2 + "tail.")
        await streamer.stop()

    asyncio.run(reply())
    assert len(slack.streams) == 1
    assert not slack.open
    assert not _open_streams
