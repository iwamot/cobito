"""Sending a conversation, and sending it again smaller when it fails.

The pure part — which turns to drop, and where the cut is recorded — is
`cobito._resend_logic`. This runs the tries: the app hands over how to send a
conversation once, and which failures are not worth another try.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator, Awaitable, Callable

from cobito._resend_logic import drop_older_replies, history_cut_metadata

logger = logging.getLogger(__name__)


class Arrival:
    """Notes whether a reply's event stream has delivered anything yet.

    A failure after something arrived is not resent: the reply has started,
    and whatever ran on the way (a tool call) may already have had its
    effect.
    """

    def __init__(self, counts: Callable[[object], bool] | None = None) -> None:
        """
        Start with nothing arrived.

        Args:
            counts (Callable[[object], bool] | None): Whether an event counts
                as the reply having started. Every event does when omitted;
                an app whose stream reports its own failure as an event
                passes one that leaves that event out.
        """
        self.arrived = False
        self._counts = counts

    async def watch[T](self, events: AsyncIterator[T]) -> AsyncIterator[T]:
        """
        Pass the events through, noting the first one that counts.

        Args:
            events (AsyncIterator[T]): The reply's event stream.

        Yields:
            T: The same events.
        """
        async for event in events:
            if self._counts is None or self._counts(event):
                self.arrived = True
            yield event


async def send_with_resend(
    replies: list[dict],
    send: Callable[[list[dict], dict | None, Arrival], Awaitable[None]],
    *,
    bot_user_id: str | None,
    event_type: str,
    resendable: Callable[[Exception], bool] | None = None,
    counts: Callable[[object], bool] | None = None,
    log_suffix: str = "",
) -> None:
    """
    Send a conversation, and again smaller each time it fails before replying.

    A failure before anything arrived may be a conversation longer than the
    model takes. It is sent once more as it was, so that a passing failure
    costs nothing, and then with its oldest replies dropped
    (`drop_older_replies`) until there is nothing more to drop. A try that sent a shortened
    conversation records where it was cut in the reply's metadata
    (`history_cut_metadata`), so the next turn starts from there. Each resend
    is logged as a warning; nothing is shown in the thread.

    Args:
        replies (list[dict]): The conversation, as Slack replies in
            chronological order.
        send (Callable[[list[dict], dict | None, Arrival], Awaitable[None]]):
            Sends the replies once and streams the reply: given the replies
            to send, the metadata for the reply's message (None unless the
            conversation was cut), and an `Arrival` to watch the reply's
            events through. It raises when the reply fails.
        bot_user_id (str | None): The bot's own user ID.
        event_type (str): The app's metadata event type for cuts.
        resendable (Callable[[Exception], bool] | None): Whether a failure is
            worth another try; every one is when omitted. A failure no
            shorter conversation can avoid — a timeout, say — is not.
        counts (Callable[[object], bool] | None): Which events count as the
            reply having started (see `Arrival`).
        log_suffix (str): Appended to the warning logged for each resend, so
            that it carries what the app's other log lines carry (a session
            ID, say).

    Raises:
        Exception: The failure of the last try, when no try succeeded, the
            failure came after something arrived, or it was not resendable.
    """
    sent = replies
    resent_unchanged = False
    dropping_tries = 0
    while True:
        arrival = Arrival(counts)
        metadata = (
            history_cut_metadata(sent[0]["ts"], event_type=event_type)
            if dropping_tries
            else None
        )
        try:
            await send(sent, metadata, arrival)
            return
        except Exception as error:
            if arrival.arrived or (resendable is not None and not resendable(error)):
                raise
            if resent_unchanged:
                dropping_tries += 1
                shorter = drop_older_replies(
                    replies, bot_user_id=bot_user_id, attempt=dropping_tries
                )
                if shorter is None:
                    raise
            else:
                shorter = sent
                resent_unchanged = True
            logger.warning(
                "The reply failed before anything arrived; resending %d of %d replies%s",
                len(shorter),
                len(replies),
                log_suffix,
                exc_info=True,
            )
            sent = shorter
