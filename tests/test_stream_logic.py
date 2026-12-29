from __future__ import annotations

from itertools import product

from slack_sdk.errors import SlackApiError
from slack_sdk.web.async_client import AsyncWebClient
from slack_sdk.web.async_slack_response import AsyncSlackResponse

from cobito._stream_logic import (
    Call,
    End,
    Message,
    PendingAppend,
    StreamState,
    Unfound,
    _known,
    _reason,
    closing,
    goes_on_in_a_new_message,
    handed,
    is_message_too_long,
    is_no_longer_streaming,
    landed,
    moved_on,
    note_after_reply,
    note_is_left,
    note_was_dropped,
    refused,
    unanswered,
    unfound_message,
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


def test_a_reply_goes_on_unless_the_message_may_hold_what_was_refused():
    for message, reason in product(
        Message, ("msg_too_long", "message_not_in_streaming_state", "ratelimited")
    ):
        error = _stream_error({"ok": False, "error": reason})
        # Closed after a close with no answer, it may have been closed by that.
        went_through = message is Message.MAYBE_CLOSED and reason != "msg_too_long"

        assert goes_on_in_a_new_message(StreamState(message=message), error) == (
            reason != "ratelimited" and not went_through
        )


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


TASK = {"type": "task_update", "id": "t1", "title": "Search"}
APPENDS = (
    PendingAppend("More.", None),
    PendingAppend("```\ncode\n", None),
    PendingAppend(None, [TASK]),
)
# What Slack has of a message, with the code block it ends inside.
DELIVERED = {
    "": None,
    "Hello": None,
    "```py\ncode\n": "```py",
    "```\ncode\n```\n": None,
}
UNOPENED = (Message.NOT_OPENED, Message.MAYBE_OPENED)


def _markdown(appends: tuple[PendingAppend, ...]) -> str:
    return "".join(append.markdown_text or "" for append in appends)


def _states() -> list[tuple[str, StreamState]]:
    """Every state a reply can be in, with what of its message was delivered."""
    return [
        (
            delivered,
            StreamState(message, delivered + _markdown(pending), pending, end, over),
        )
        for delivered, count, message, end, over in product(
            DELIVERED, range(3), Message, End, (False, True)
        )
        for pending in product(APPENDS, repeat=count)
    ]


def test_an_append_handed_over_is_pending_after_the_others():
    for (_, state), append, last in product(_states(), APPENDS, (False, True)):
        after = handed(state, append, last=last)

        assert after.pending == (*state.pending, append)
        assert after.text == state.text + (append.markdown_text or "")
        assert after.end is (End.HANDED if last else state.end)
        assert (after.message, after.abandoned) == (state.message, state.abandoned)


NOTHING = [PendingAppend(text, chunks) for text in (None, "") for chunks in (None, [])]


def test_a_close_hands_over_the_end_of_a_reply_or_leaves_it_as_it_ended():
    for _, state in _states():
        if state.abandoned:
            continue
        for append in NOTHING:
            assert closing(state, append, started=True) == state
        for append, started in product(APPENDS, (False, True)):
            after = closing(state, append, started=started)

            assert after is not None
            assert after.pending == (*state.pending, append)
            assert after.end is End.HANDED
            assert after.message is state.message


def test_a_reply_given_up_or_never_started_has_nothing_to_close():
    for _, state in _states():
        for append in NOTHING:
            assert closing(state, append, started=False) is None
        if state.abandoned:
            for append, started in product((*NOTHING, *APPENDS), (False, True)):
                assert closing(state, append, started=started) is None


def test_what_landed_is_no_longer_pending_and_shows_the_message_was_opened():
    for _, state in _states():
        after = landed(state)

        assert not after.pending
        assert after.message not in UNOPENED
        assert (after.message is Message.MAYBE_CLOSED) == (
            state.message is Message.MAYBE_CLOSED
        )
        assert (after.text, after.end, after.abandoned) == (
            state.text,
            state.end,
            state.abandoned,
        )


def test_a_call_with_no_answer_may_have_gone_through():
    for (_, state), call, opened in product(_states(), Call, (False, True)):
        after = unanswered(state, call, opened=opened)

        # It is not known to have arrived, so it is still there to replay.
        assert (after.text, after.pending) == (state.text, state.pending)
        assert after.abandoned == state.abandoned
        if not opened:
            assert after.message is Message.MAYBE_OPENED
        elif call is Call.APPEND:
            assert after.message not in UNOPENED
            assert (after.message is Message.MAYBE_CLOSED) == (
                state.message is Message.MAYBE_CLOSED
            )
        else:
            assert after.message is Message.MAYBE_CLOSED


def test_only_a_call_that_carried_the_end_may_have_delivered_it():
    # A start made to close a message that never opened carries nothing, and
    # neither does a bare close.
    carriers = {
        (Call.APPEND, False): End.IN_UNANSWERED_START,
        (Call.CLOSE, True): End.IN_UNANSWERED_CLOSE,
    }
    for (_, state), call, opened in product(_states(), Call, (False, True)):
        after = unanswered(state, call, opened=opened)

        if state.end is End.HANDED:
            assert after.end is carriers.get((call, opened), End.HANDED)
        else:
            assert after.end is state.end


def test_a_refused_call_changes_only_what_is_known_of_the_message():
    for (_, state), opened, closed in product(_states(), (False, True), (False, True)):
        after = refused(state, opened=opened, no_longer_streaming=closed)

        assert (after.text, after.pending, after.end, after.abandoned) == (
            state.text,
            state.pending,
            state.end,
            state.abandoned,
        )
        if closed:
            assert after.message is Message.MAYBE_CLOSED
        elif opened and state.message in UNOPENED:
            assert after.message is Message.OPENED
        else:
            assert after.message is state.message


def test_a_new_message_starts_afresh_with_what_was_not_delivered_to_replay():
    for delivered, state in _states():
        after, replay, fence = moved_on(state)

        assert delivered + _markdown(replay) == state.text
        assert replay == state.pending
        assert fence == DELIVERED[delivered]
        assert (after.text, after.pending) == ("", ())
        # What is known of the message left behind says nothing of the new one,
        # but one that may be open is still to be looked for.
        assert after.message in UNOPENED
        assert (after.message is Message.MAYBE_OPENED) == (
            state.message is Message.MAYBE_OPENED
        )
        assert (after.end is End.NOT_HANDED) == bool(replay)
        assert after.abandoned == state.abandoned

        # Replayed, the last of them is what the reply ends with again.
        for count, append in enumerate(replay, start=1):
            assert after.end is End.NOT_HANDED
            after = handed(after, append, last=count == len(replay))
        assert after.end is End.HANDED
        assert after.pending == replay


NOTE = PendingAppend("The note.", None)


def test_the_note_is_given_again_only_when_the_new_message_never_got_it():
    for _, state in _states():
        given = handed(state, NOTE, last=True)
        assert not note_was_dropped(given)

        # Moving on fails with only so many of the appends replayed.
        for replayed in range(len(given.pending) + 1):
            after, replay, _ = moved_on(given)
            for count, append in enumerate(replay[:replayed], start=1):
                after = handed(after, append, last=count == len(replay))

            assert note_was_dropped(after) == (NOTE not in after.pending)


def test_the_note_is_left_only_when_it_is_there_whatever_an_unanswered_close_did():
    for _, state in _states():
        if state.message in UNOPENED:
            continue
        maybe_closed = state.message is Message.MAYBE_CLOSED
        for call in (Call.CLOSE, Call.BARE_CLOSE):
            # Whether the note is there, each time closing told the same.
            there: dict[bool, set[bool]] = {}
            for went_through, was_closed in product((False, True), repeat=2):
                if was_closed and not maybe_closed:
                    continue
                is_open, noted = not was_closed, False
                # The first close gets no answer, whether it went through or not.
                if went_through and is_open:
                    is_open, noted = False, call is Call.CLOSE
                # The second closes the message with the note, or is told that it
                # was closed already.
                there.setdefault(is_open, set()).add(noted or is_open)

            after = unanswered(handed(state, NOTE, last=True), call, opened=True)
            for closed, notes in there.items():
                told = (
                    landed(after)
                    if closed
                    else refused(after, opened=True, no_longer_streaming=True)
                )
                assert note_is_left(state, told, closed=closed) == (notes == {True})


def test_a_message_is_looked_for_only_when_one_may_be_open_unknown():
    for (_, state), note_given in product(_states(), (False, True)):
        started = handed(state, NOTE, last=True) if note_given else state
        for call, opened in product(Call, (False, True)):
            after = unanswered(started, call, opened=opened)
            found = unfound_message(after, note_given=note_given)

            assert (found is None) == opened
            if note_given and not opened:
                # Only the start an append makes carries what is pending.
                assert (found is Unfound.WITH_NOTE) == (call is Call.APPEND)
            else:
                assert found is not Unfound.WITH_NOTE
            # The message has told its timestamp since.
            assert unfound_message(landed(after), note_given=note_given) is None


def test_a_reason_is_what_slack_answered_if_it_answered():
    for reason in ("msg_too_long", "", None, 42):
        assert _reason(_stream_error({"ok": False, "error": reason})) == reason
    for response in (None, {"error": "msg_too_long"}, "msg_too_long"):
        assert _reason(SlackApiError("msg_too_long", response)) is None


def test_a_timestamp_shows_a_message_was_opened_and_nothing_of_its_end():
    unopened = (Message.NOT_OPENED, Message.MAYBE_OPENED)
    for message in Message:
        assert _known(message, opened=False) is message
        known = _known(message, opened=True)
        assert known not in unopened
        assert known is (Message.OPENED if message in unopened else message)
