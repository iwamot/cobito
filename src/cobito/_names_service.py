"""Looking up what a thread's people and apps are called.

A `DisplayNames` keeps what it has looked up for as long as the caller keeps
it — typically one per bot, made at startup — since a person's display name
rarely changes mid-conversation and every turn of a thread names the same
few people again.
"""

from __future__ import annotations

import logging
from collections.abc import Collection

from slack_sdk.errors import SlackApiError
from slack_sdk.web.async_client import AsyncWebClient

from cobito._thread_logic import pick_display_name

logger = logging.getLogger(__name__)

# users.info answers that will not change however often they are asked:
# the ID names nobody the bot can see.
_LASTING_MISSES = frozenset({"user_not_found"})


class DisplayNames:
    """What a thread's people and apps are called, as looked up so far.

    Remembers the names it found, and the IDs that have none to find: an ID
    that names nobody, or somebody with no name filled in. A lookup that
    failed for a passing reason (rate limiting, a dropped connection) is not
    remembered, so the next turn asks again. Without the users:read scope it
    stops looking up altogether, since that never answers.
    """

    def __init__(self) -> None:
        self._names: dict[str, str] = {}
        self._unnamed: set[str] = set()
        self._readable = True

    def known(self, user_ids: Collection[str]) -> dict[str, str]:
        """
        Give the names already found for these IDs.

        Args:
            user_ids (Collection[str]): Slack IDs.

        Returns:
            dict[str, str]: Names by Slack ID, for those that have one.
        """
        return {uid: self._names[uid] for uid in user_ids if uid in self._names}

    def to_look_up(self, user_ids: Collection[str]) -> list[str]:
        """
        Say which of these IDs are still worth a users.info call.

        Args:
            user_ids (Collection[str]): Slack IDs.

        Returns:
            list[str]: The IDs neither named nor known to have no name, in
                the order given; none once lookups have stopped.
        """
        if not self._readable:
            return []
        return [
            uid
            for uid in dict.fromkeys(user_ids)
            if uid not in self._names and uid not in self._unnamed
        ]

    def remember(self, user_id: str, name: str | None) -> None:
        """
        Keep what a lookup found.

        Args:
            user_id (str): The Slack ID looked up.
            name (str | None): Its name, or None when it has none to find.

        Returns:
            None
        """
        if name is None:
            self._unnamed.add(user_id)
        else:
            self._names[user_id] = name

    def remember_failure(self, user_id: str, error: str | None) -> None:
        """
        Keep what a failed lookup says, where it says something lasting.

        Args:
            user_id (str): The Slack ID looked up.
            error (str | None): The `error` Slack answered with, if any.

        Returns:
            None
        """
        if error == "missing_scope":
            self._readable = False
        elif error in _LASTING_MISSES:
            self._unnamed.add(user_id)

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
        for user_id in self.to_look_up(user_ids):
            try:
                user = (await client.users_info(user=user_id))["user"]
            except SlackApiError as error:
                reason = error.response.get("error")
                self.remember_failure(
                    user_id, reason if isinstance(reason, str) else None
                )
                logger.debug("Failed to look up %s", user_id, exc_info=True)
                if not self._readable:
                    break
                continue
            except Exception:
                logger.debug("Failed to look up %s", user_id, exc_info=True)
                continue
            self.remember(user_id, pick_display_name(user))
        return self.known(user_ids)
