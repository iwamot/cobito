"""Pure logic for where a paused run is kept, and what as."""

from __future__ import annotations

import json

# The one prefix the runs are kept under, for permissions and lifecycle
# rules to name.
PAUSED_RUN_KEY_PREFIX = "paused-runs/"


def paused_run_key(run_id: str) -> str:
    """
    Name the object a paused run is kept as.

    Args:
        run_id (str): What tells the run from every other.

    Returns:
        str: The object's key.
    """
    return f"{PAUSED_RUN_KEY_PREFIX}{run_id}.json"


class NotAPausedRunError(ValueError):
    """What was to be kept, or was kept, as a paused run is not JSON."""


def paused_run_content(run: object) -> bytes | NotAPausedRunError:
    """
    Write a paused run as what its object holds.

    Args:
        run (object): The run, any JSON value.

    Returns:
        bytes | NotAPausedRunError: The content; or, returned rather than
            raised, that the run is no JSON value.
    """
    try:
        return json.dumps(run).encode("utf-8")
    except (TypeError, ValueError, RecursionError):
        return NotAPausedRunError("A paused run is a JSON value.")


def read_paused_run(content: bytes) -> object:
    """
    Read a paused run from what its object holds.

    Args:
        content (bytes): What the object holds.

    Returns:
        object: The run, as it was kept; or a `NotAPausedRunError`, returned
            rather than raised, when the content is not JSON.
    """
    try:
        return json.loads(content)
    except (ValueError, RecursionError):
        return NotAPausedRunError("What was kept as a paused run is not JSON.")
