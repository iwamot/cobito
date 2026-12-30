"""Looking up what a thread's people and apps are called.

A `DisplayNames` keeps what it has looked up for as long as the caller keeps
it — typically one per bot, made at startup — since a person's display name
rarely changes mid-conversation and every turn of a thread names the same
few people again.
"""

from __future__ import annotations

import logging
from collections.abc import Collection

from slack_sdk.web.async_client import AsyncWebClient

from cobito._names_logic import (
    KnownNames,
    is_worth_looking_up,
    names_of,
    with_failure,
    with_user,
)

logger = logging.getLogger(__name__)


class DisplayNames:
    """What a thread's people and apps are called, as looked up so far.

    Remembers the names it found, and the IDs that have none to find: an ID
    that names nobody, or somebody with no name filled in. A lookup that
    failed for a passing reason (rate limiting, a dropped connection) is not
    remembered, so the next turn asks again. Without the users:read scope it
    stops looking up altogether, since that never answers.
    """

    def __init__(self) -> None:
        self._known = KnownNames()

    async def fetch(
        self, client: AsyncWebClient, user_ids: Collection[str]
    ) -> dict[str, str]:
        """
        Look up what these people and apps are called.

        A thread shows names, not IDs, so the conversation the model is given
        says the same. Whoever cannot be looked up is left out, and their ID
        travels as it was: a name is worth a call, never a failed reply.

        Args:
            client (AsyncWebClient): The Slack Web API client.
            user_ids (Collection[str]): The Slack IDs the conversation
                mentions.

        Returns:
            dict[str, str]: Names by Slack ID, for those that have one.
        """
        for user_id in dict.fromkeys(user_ids):
            if is_worth_looking_up(self._known, user_id):
                await self._look_up(client, user_id)
        return names_of(self._known, user_ids)

    async def _look_up(self, client: AsyncWebClient, user_id: str) -> None:
        """Look one up, and remember what that tells."""
        try:
            user = (await client.users_info(user=user_id)).get("user")
        except Exception as error:
            logger.debug("Failed to look up %s", user_id, exc_info=True)
            self._known = with_failure(self._known, user_id, error)
        else:
            self._known = with_user(self._known, user_id, user)
