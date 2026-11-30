"""The fixed notes an app leaves in a thread when a reply does not finish.

Deliberately not configurable, so the frame around the conversation reads
the same on every deployment and every app built on cobito.
"""

from __future__ import annotations

# For a reply that failed. The failure itself goes to the log: its text can
# carry internals, so the thread gets only this pointer.
REPLY_FAILURE_TEXT = ":warning: Failed to reply. Please check the app logs."

# Appended to a reply a shutdown cut off. Unlike the failure above, this one
# lands under the half-written answer it interrupted, so it says the answer
# is unfinished as well as why.
SHUTDOWN_TEXT = (
    ":warning: The app is shutting down. This reply is incomplete — please try again."
)

# For a reply that sent nothing for long enough to be cut off as a stalled
# one — whether the model or an agent behind it went quiet. It may read
# under a half-written reply or on its own, so it says nothing about where
# the reply got to.
TIMEOUT_TEXT = (
    ":warning: Nothing came back for too long, so this reply was ended. "
    "It may just be slow — please ask again."
)
