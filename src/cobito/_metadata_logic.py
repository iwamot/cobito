"""Pure logic for what fits in a Slack message's metadata.

An app that keeps no state of its own can keep a question's state in the
metadata of the message that asks it. Slack keeps little there, and posts a
message whose metadata is over the limit without any, so the app has to
measure first.
"""

from __future__ import annotations

import json

# The most metadata Slack keeps on a message. Over it, the message posts
# without any (measured on 2026-12-03).
METADATA_MAX_BYTES = 4000


def metadata_bytes(metadata: dict) -> int:
    """
    Measure message metadata the way Slack counts it against its limit.

    Slack counts the metadata as ASCII JSON with slashes escaped too.

    Args:
        metadata (dict): The `metadata` argument of chat.postMessage.

    Returns:
        int: Its size in bytes.
    """
    encoded = json.dumps(metadata, separators=(",", ":"))
    return len(encoded) + encoded.count("/")
