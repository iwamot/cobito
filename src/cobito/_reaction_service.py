"""Marks a Slack post with a waiting reaction while the app works on it.

The marker sits on the post being worked on for as long as the app is on
it; it comes off when the run ends, whether that is a finished reply or a
reported failure. Both sides are best-effort — an install that predates
the reactions:write scope simply goes without the marker, and a call that
Slack refuses, that loses its connection, or that times out leaves the
reply to go on as it would have.
"""

from __future__ import annotations

import logging

import aiohttp
from slack_sdk.errors import SlackApiError
from slack_sdk.web.async_client import AsyncWebClient

logger = logging.getLogger(__name__)

# The waiting marker — deliberately not configurable, so the frame around
# the conversation reads the same on every deployment.
WAITING_REACTION = "eyes"

# How a reactions call fails: Slack answers with an error, or the request
# does not get an answer. The SDK raises aiohttp's own errors for the second,
# after retrying a dropped connection once.
_CALL_FAILURES = (SlackApiError, aiohttp.ClientError, TimeoutError)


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

        A call that loses its connection or times out may have put the
        marker on all the same, so `clear` still tries to take it off. Only
        an answer from Slack saying it failed, such as a missing scope, is
        taken to mean the marker is not there.

        Returns:
            None
        """
        try:
            await self._client.reactions_add(
                channel=self._channel_id,
                timestamp=self._message_ts,
                name=WAITING_REACTION,
            )
        except SlackApiError:
            logger.debug("Could not add the waiting reaction", exc_info=True)
            return
        except _CALL_FAILURES:
            logger.debug(
                "Could not tell whether the waiting reaction was added", exc_info=True
            )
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
        except _CALL_FAILURES:
            logger.debug("Could not remove the waiting reaction", exc_info=True)
