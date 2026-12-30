"""Pure logic for where a paused run is kept."""

from __future__ import annotations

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
