from __future__ import annotations

from itertools import product

from slack_sdk.errors import SlackApiError
from slack_sdk.web.async_client import AsyncWebClient
from slack_sdk.web.async_slack_response import AsyncSlackResponse

from cobito._stream_logic import (
    is_message_too_long,
    is_no_longer_streaming,
    note_after_reply,
    unheld_streaming_message,
)

REPLIES = ("the sender dete", "Done.", "- item", "x\n", "```\ncode", "表 |")
NOTES = (":warning: Stopped.", "Two\nlines")


def test_a_note_opens_a_paragraph_of_its_own_after_the_reply():
    for reply, note in product(REPLIES, NOTES):
        whole = reply + note_after_reply(note)

        assert whole.startswith(reply)
        assert whole.endswith(note)
        between = whole[len(reply) : -len(note)]
        assert between.count("\n") >= 2
        assert not between.strip()


def _stream_error(data: dict) -> SlackApiError:
    response = AsyncSlackResponse(
        client=AsyncWebClient(),
        http_verb="POST",
        api_url="https://slack.com/api/chat.appendStream",
        req_args={},
        data=data,
        headers={},
        status_code=200,
    )
    return SlackApiError("The request to the Slack API failed.", response)


def test_a_stream_error_is_told_by_the_reason_slack_gives():
    full, closed = "msg_too_long", "message_not_in_streaming_state"
    for reason in (full, closed, "ratelimited", "internal_error", "", None, 42):
        error = _stream_error({"ok": False, "error": reason})

        assert is_message_too_long(error) == (reason == full)
        assert is_no_longer_streaming(error) == (reason == closed)
    # The words of an error that carries no answer tell nothing.
    for error in (_stream_error({"ok": False}), SlackApiError(full, None)):
        assert not is_message_too_long(error)
        assert not is_no_longer_streaming(error)


def test_the_newest_message_streaming_that_no_stream_holds_is_found():
    for count in range(5):
        for states in product((None, "completed", "in_progress"), repeat=count):
            messages = [
                {"ts": f"{n}.0", **({"streaming_state": state} if state else {})}
                for n, state in enumerate(states)
            ]
            for held_by in product((False, True), repeat=count):
                held = {f"{n}.0" for n, holds in enumerate(held_by) if holds} | {None}
                candidates = [
                    n
                    for n in range(count)
                    if states[n] == "in_progress" and not held_by[n]
                ]

                assert unheld_streaming_message(messages, held) == (
                    f"{max(candidates)}.0" if candidates else None
                ), (states, held)
