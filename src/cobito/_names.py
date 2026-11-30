"""Looking up what a thread's people and apps are called.

Names are kept for the life of the process: a person's display name rarely
changes mid-conversation, and every turn of a thread names the same few
people again.
"""

from __future__ import annotations

import logging
from collections.abc import Collection

from slack_sdk.errors import SlackApiError
from slack_sdk.web.async_client import AsyncWebClient

from cobito._thread_logic import pick_display_name

logger = logging.getLogger(__name__)

# Names already looked up, by Slack ID.
_display_names: dict[str, str] = {}

# Whether users.info can answer at all. Without the users:read scope it never
# will, so the lookups stop rather than spend a round trip per speaker on
# every turn.
_names_readable = True


async def fetch_display_names(
    client: AsyncWebClient, user_ids: Collection[str]
) -> dict[str, str]:
    """
    Look up what a thread's people and apps are called.

    A thread shows names, not IDs, so the conversation the model is given
    says the same. Whoever cannot be looked up is left out, and their ID
    travels as it was: a name is worth a call, never a failed reply.

    Args:
        client (AsyncWebClient): The Slack Web API client.
        user_ids (Collection[str]): The Slack IDs the conversation mentions.

    Returns:
        dict[str, str]: Names by Slack ID, for those that have one.
    """
    global _names_readable
    for user_id in [uid for uid in user_ids if uid not in _display_names]:
        if not _names_readable:
            break
        try:
            user = (await client.users_info(user=user_id))["user"]
        except SlackApiError as error:
            _names_readable = error.response.get("error") != "missing_scope"
            logger.debug("Failed to look up %s", user_id, exc_info=True)
            continue
        except Exception:
            logger.debug("Failed to look up %s", user_id, exc_info=True)
            continue
        name = pick_display_name(user)
        if name is not None:
            _display_names[user_id] = name
    return {uid: _display_names[uid] for uid in user_ids if uid in _display_names}
