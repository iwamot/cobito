"""Marks a Slack post with a waiting reaction while the app works on it."""

from __future__ import annotations

import logging
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from slack_sdk.web.async_client import AsyncWebClient

logger = logging.getLogger(__name__)

# The waiting marker — deliberately not configurable, so the frame around
# the conversation reads the same on every deployment.
WAITING_REACTION = "eyes"


@asynccontextmanager
async def waiting_reaction(
    client: AsyncWebClient, *, channel_id: str, message_ts: str
) -> AsyncGenerator[None]:
    """
    Have a post marked as being worked on while the body runs.

    However the body ends, the mark goes. It is only a marker, so a call that
    fails is let go: an install that predates the reactions:write scope
    simply goes without it.

    Args:
        client (AsyncWebClient): The Slack Web API client.
        channel_id (str): The ID of the channel holding the post.
        message_ts (str): The timestamp of the post to mark.
    """
    try:
        await _mark(client, channel_id, message_ts)
        yield
    finally:
        # Whatever came of marking: a call that got no answer, or that the app
        # was cancelled in, may have put the mark on all the same.
        await _unmark(client, channel_id, message_ts)


async def _mark(client: AsyncWebClient, channel_id: str, message_ts: str) -> None:
    """Put the marker on the post; a failure leaves it off."""
    try:
        await client.reactions_add(
            channel=channel_id, timestamp=message_ts, name=WAITING_REACTION
        )
    except Exception:
        logger.debug("Could not add the waiting reaction", exc_info=True)


async def _unmark(client: AsyncWebClient, channel_id: str, message_ts: str) -> None:
    """Take the marker off the post; a failure leaves it on."""
    try:
        await client.reactions_remove(
            channel=channel_id, timestamp=message_ts, name=WAITING_REACTION
        )
    except Exception:
        logger.debug("Could not remove the waiting reaction", exc_info=True)
