"""What closing a streamed message says and leaves when Slack fails it.

The message is a fake that is open or closed. A close with no answer may
have gone through or not, so it is tried once more, and Slack saying the
message is no longer streaming then tells that it was closed already.
"""

from __future__ import annotations

import asyncio

import pytest
from footfault import Failure, Patch, Result, check, run
from slack_sdk.models.messages.chunk import MarkdownTextChunk
from test_reply_failures import (
    ANY_CALL,
    CHANNEL,
    SLACK_ERROR,
    THREAD,
    FakeSlack,
    slack_error,
)

from cobito._stream_service import (
    _close_even_if_refused,
    _close_making_sure,
    _close_unanswered_start,
)
from cobito._texts import REPLY_FAILURE_TEXT


class Message:
    """A streamed message, which closes once."""

    def __init__(self) -> None:
        self.open = True

    async def close(self) -> None:
        if not self.open:
            raise slack_error("message_not_in_streaming_state")
        self.open = False

    def close_unanswered(self) -> None:
        """The message closes, and the call times out before Slack says so."""
        self.open = False
        raise TimeoutError


@pytest.mark.parametrize(
    ("closing", "tries"), [(_close_making_sure, 2), (_close_even_if_refused, 4)]
)
def test_a_close_is_tried_again_and_tells_whether_it_closed_the_message(
    closing, tries: int
):
    message = Message()
    unanswered = Failure(message.close_unanswered)
    runs = run(
        closing,
        args=lambda: [message.close, message.close],
        patches=[Patch(message.close, failures=[*ANY_CALL, unanswered])],
        reset=[message],
    )
    assert next(runs).return_value is True
    assert not message.open

    def the_message_is_closed_unless_it_raises(result: Result[bool]) -> None:
        assert not message.open or result.raised is not None

    def it_was_closed_already_only_when_a_close_had_no_answer(
        result: Result[bool],
    ) -> None:
        if result.raised is None:
            assert result.return_value == (unanswered not in result.failures())

    def it_is_tried_again_and_not_for_ever(result: Result[bool]) -> None:
        assert len(result.calls()) <= tries

    def a_refusal_is_final_only_where_it_may_not_pass(result: Result[bool]) -> None:
        if result.failures() == [SLACK_ERROR]:
            assert (result.raised is None) == (closing is _close_even_if_refused)

    def one_close_with_no_answer_does_not_fail_it(result: Result[bool]) -> None:
        if len(result.failures()) == 1 and SLACK_ERROR not in result.failures():
            assert result.raised is None

    check(
        runs,
        the_message_is_closed_unless_it_raises,
        it_was_closed_already_only_when_a_close_had_no_answer,
        it_is_tried_again_and_not_for_ever,
        a_refusal_is_final_only_where_it_may_not_pass,
        one_close_with_no_answer_does_not_fail_it,
    )


@pytest.mark.parametrize("opened_with", ["Hello", REPLY_FAILURE_TEXT])
def test_a_message_opened_with_no_answer_is_found_and_closed_with_one_note(
    opened_with: str,
):
    slack = FakeSlack()
    asyncio.run(
        slack.chat_startStream(chunks=[MarkdownTextChunk(text=opened_with)]),
    )
    has_note = opened_with == REPLY_FAILURE_TEXT
    runs = run(
        _close_unanswered_start,
        args=[slack, CHANNEL, THREAD, None if has_note else REPLY_FAILURE_TEXT],
        patches=[
            Patch(slack.conversations_replies, failures=ANY_CALL),
            Patch(slack.chat_stopStream, failures=ANY_CALL),
        ],
        reset=[slack],
    )
    assert next(runs).return_value is True
    assert not slack.open
    assert slack.text().count(REPLY_FAILURE_TEXT) == 1

    def the_note_is_there_once_unless_it_raises(result: Result[bool]) -> None:
        notes = slack.text().count(REPLY_FAILURE_TEXT)
        if result.raised is None:
            assert (result.return_value, notes) == (True, 1)
        else:
            assert notes == has_note

    def it_raises_only_when_the_thread_was_not_read_or_the_note_not_left(
        result: Result[bool],
    ) -> None:
        unread = bool(result.failed_calls(to=slack.conversations_replies))
        assert (result.raised is not None) == (
            unread or (not has_note and bool(slack.open))
        )

    check(
        runs,
        the_note_is_there_once_unless_it_raises,
        it_raises_only_when_the_thread_was_not_read_or_the_note_not_left,
    )
