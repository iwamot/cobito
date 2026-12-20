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

from footfault import Boundary, cases
from test_reply_failures import ANY_CALL, CHANNEL, FULL, THREAD, FakeSlack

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

    def before() -> None:
        slack.reset()
        _open_streams.clear()

    runs = cases(
        shut_down,
        [Boundary(slack, "chat_stopStream", failures=[*ANY_CALL, FULL])],
        before=before,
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

    checked = 0
    for case in runs:
        checked += 1
        assert case.result is None, case
        assert not _open_streams, case
        [refused] = [str(call.kwargs["ts"]) for call in case.calls if call.failure]
        # The one refused is left as it was, open; the others are closed
        # with the note, as when nothing fails.
        assert slack.open == {refused}, case
        assert SHUTDOWN_TEXT not in slack.streams[refused], case
        assert slack.streams == {**closed, refused: slack.streams[refused]}, case
        assert not slack.posts, case
    assert checked == REPLIES * (len(ANY_CALL) + 1)
