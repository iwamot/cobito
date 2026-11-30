"""Turn a Slack thread into a conversation for an AI agent, and stream the reply back."""

from __future__ import annotations

from cobito._reaction import WAITING_REACTION, WaitingReaction
from cobito._resend import apply_history_cut, drop_older_turns, history_cut_metadata
from cobito._stream import RotatingChatStream, close_open_streams
from cobito._stream_logic import note_after_reply
from cobito._tools import PLAN_TITLE, ToolUse, tool_chunks

try:
    from cobito._version import __version__
except ImportError:
    __version__ = "0.0.0+unknown"

__all__ = [
    "PLAN_TITLE",
    "WAITING_REACTION",
    "RotatingChatStream",
    "ToolUse",
    "WaitingReaction",
    "__version__",
    "apply_history_cut",
    "close_open_streams",
    "drop_older_turns",
    "history_cut_metadata",
    "note_after_reply",
    "tool_chunks",
]
