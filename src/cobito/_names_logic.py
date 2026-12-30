"""Pure logic for what is remembered of the names that were looked up."""

from __future__ import annotations

from collections.abc import Collection, Mapping
from dataclasses import dataclass, field, replace

from cobito._errors_logic import error_reason
from cobito._replies_logic import pick_display_name

# users.info answers that will not change however often they are asked:
# the ID names nobody the bot can see.
_LASTING_MISSES = frozenset({"user_not_found"})


@dataclass(frozen=True)
class KnownNames:
    """What people and apps are called, as looked up so far."""

    names: Mapping[str, str] = field(default_factory=dict)
    # The IDs that have no name to find.
    unnamed: frozenset[str] = frozenset()
    # The bot may look names up.
    readable: bool = True


def names_of(known: KnownNames, user_ids: Collection[str]) -> dict[str, str]:
    """
    Give the names already found for these IDs.

    Args:
        known (KnownNames): What was looked up so far.
        user_ids (Collection[str]): Slack IDs.

    Returns:
        dict[str, str]: Names by Slack ID, for those that have one.
    """
    return {uid: known.names[uid] for uid in user_ids if uid in known.names}


def is_worth_looking_up(known: KnownNames, user_id: str) -> bool:
    """
    Tell whether a lookup could give a name that is not known yet.

    Args:
        known (KnownNames): What was looked up so far.
        user_id (str): The Slack ID.

    Returns:
        bool: False for one that is named or known to have no name, and for
            any once the bot turned out not to be allowed to look names up.
    """
    return (
        known.readable and user_id not in known.names and user_id not in known.unnamed
    )


def with_user(known: KnownNames, user_id: str, user: object) -> KnownNames:
    """
    Remember what a lookup found.

    Args:
        known (KnownNames): What was looked up so far.
        user_id (str): The Slack ID looked up.
        user (object): The user `users.info` gave.

    Returns:
        KnownNames: That with the user's name, or with the ID as one that has
            none.
    """
    name = pick_display_name(user)
    if name is None:
        return replace(known, unnamed=known.unnamed | {user_id})
    return replace(known, names={**known.names, user_id: name})


def with_failure(known: KnownNames, user_id: str, error: Exception) -> KnownNames:
    """
    Remember what a failed lookup says, where it says something lasting.

    Args:
        known (KnownNames): What was looked up so far.
        user_id (str): The Slack ID looked up.
        error (Exception): What the call raised.

    Returns:
        KnownNames: What is known after it; as it was for a failure that may
            pass.
    """
    reason = error_reason(error)
    if reason == "missing_scope":
        return replace(known, readable=False)
    if reason in _LASTING_MISSES:
        return replace(known, unnamed=known.unnamed | {user_id})
    return known
