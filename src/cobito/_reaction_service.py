"""Marks a Slack post with a waiting reaction while the app works on it.

The marker sits on the post being worked on for as long as the app is on
it; it comes off when the run ends, whether that is a finished reply or a
reported failure. Both sides are best-effort — an install that predates
the reactions:write scope simply goes without the marker, and a call that
fails, in whatever way, leaves the reply to go on as it would have.
"""

from __future__ import annotations

import logging

from slack_sdk.errors import SlackApiError
from slack_sdk.web.async_client import AsyncWebClient

from cobito._errors_logic import error_reason, may_have_gone_through

logger = logging.getLogger(__name__)

# The waiting marker — deliberately not configurable, so the frame around
# the conversation reads the same on every deployment.
WAITING_REACTION = "eyes"


class WaitingReaction:
    """The waiting marker on one Slack post, added once and cleared once."""

    def __init__(
        self,
        client: AsyncWebClient,
        *,
        channel_id: str,
        message_ts: str,
    ) -> None:
        """
        Bind the marker to the post it will sit on.

        Args:
            client (AsyncWebClient): The Slack Web API client.
            channel_id (str): The ID of the channel holding the post.
            message_ts (str): The timestamp of the post to mark.
        """
        self._client = client
        self._channel_id = channel_id
        self._message_ts = message_ts
        self._active = False

    async def add(self) -> None:
        """
        Put the marker on the post; a failure just leaves it off.

        A call that gets no answer from Slack may have put the marker on all
        the same, so `clear` still tries to take it off. So it does when Slack
        says the marker is there already, as when the SDK sends the call again
        after losing the connection. Only another refusal, such as a missing
        scope, is taken to mean the marker is not there.

        Returns:
            None
        """
        try:
            await self._client.reactions_add(
                channel=self._channel_id,
                timestamp=self._message_ts,
                name=WAITING_REACTION,
            )
        except Exception as error:
            logger.debug("Could not add the waiting reaction", exc_info=True)
            already = (
                isinstance(error, SlackApiError)
                and error_reason(error) == "already_reacted"
            )
            self._active = already or may_have_gone_through(error)
        else:
            self._active = True

    async def clear(self) -> None:
        """
        Take the marker off the post. Idempotent — later calls no-op.

        Returns:
            None
        """
        if not self._active:
            return
        self._active = False
        try:
            await self._client.reactions_remove(
                channel=self._channel_id,
                timestamp=self._message_ts,
                name=WAITING_REACTION,
            )
        except Exception:
            logger.debug("Could not remove the waiting reaction", exc_info=True)
