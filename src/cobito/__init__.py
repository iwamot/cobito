"""Turn a Slack thread into a conversation for an AI agent, and stream the reply back."""

from __future__ import annotations

from cobito._errors_logic import may_have_gone_through
from cobito._events_logic import (
    determine_thread_ts_to_reply,
    is_post_from_bot,
    is_post_in_dm,
    is_post_mentioned,
    is_retried_request,
)
from cobito._file_cache_logic import FILE_KEY_PREFIX
from cobito._file_cache_service import S3FileCache, s3_file_cache
from cobito._files_logic import (
    CONVERSE_FORMATS,
    MAX_BYTES_BY_MODALITY,
    MAX_SLOTS_BY_MODALITY,
    FileToFetch,
    Modality,
    parse_file_input_modalities,
    select_files,
)
from cobito._files_service import FileCache, fetch_files
from cobito._form_answer_logic import FormValue, describe_answer, read_form
from cobito._form_blocks_logic import (
    FormButton,
    build_form_blocks,
    replace_form_blocks,
    show_form_problems,
)
from cobito._form_schema_logic import (
    MAX_FORM_CHOICES,
    Form,
    FormChoice,
    FormField,
    parse_form,
)
from cobito._metadata_logic import METADATA_MAX_BYTES, metadata_bytes
from cobito._names_service import DisplayNames
from cobito._paused_runs_logic import PAUSED_RUN_KEY_PREFIX
from cobito._paused_runs_service import S3PausedRuns
from cobito._payload_logic import (
    MAX_PAYLOAD_BYTES,
    compact_to_payload_budget,
    file_payload_bytes,
    reply_payload_bytes,
)
from cobito._queue_logic import queue_region, scopes_from_header
from cobito._queue_service import QueueClient, answer_queued_message, poll_queue
from cobito._reaction_service import WAITING_REACTION, waiting_reaction
from cobito._render_logic import FileOutput, ReplyEvent, TextDelta, ToolResult
from cobito._render_service import ReplyRenderer
from cobito._replies_logic import (
    Masks,
    build_reply_text,
    collect_user_ids,
    is_bot_reply,
    pick_display_name,
)
from cobito._requests_logic import (
    NotARequestError,
    QueuedRequest,
    add_request,
    opening_text,
    parse_queued_request,
)
from cobito._requests_service import post_opening
from cobito._resend_logic import (
    apply_history_cut,
    drop_older_replies,
    history_cut_metadata,
)
from cobito._resend_service import Arrival, send_with_resend
from cobito._s3_service import GetObjectResponse, S3Client
from cobito._stream_service import RotatingChatStream, streamed_reply
from cobito._texts import REPLY_FAILURE_TEXT, SHUTDOWN_TEXT, TIMEOUT_TEXT
from cobito._threads_logic import build_reply_from_post
from cobito._threads_service import ParentMentions, get_replies, is_addressed_to_bot
from cobito._tools_logic import PLAN_TITLE, Thinking, ToolUse, tool_chunks

try:
    from cobito._version import __version__
except ImportError:
    __version__ = "0.0.0+unknown"

from cobito._time_zone_service import find_time_zone

__all__ = [
    "CONVERSE_FORMATS",
    "FILE_KEY_PREFIX",
    "MAX_BYTES_BY_MODALITY",
    "MAX_FORM_CHOICES",
    "MAX_PAYLOAD_BYTES",
    "MAX_SLOTS_BY_MODALITY",
    "METADATA_MAX_BYTES",
    "PAUSED_RUN_KEY_PREFIX",
    "PLAN_TITLE",
    "REPLY_FAILURE_TEXT",
    "SHUTDOWN_TEXT",
    "TIMEOUT_TEXT",
    "WAITING_REACTION",
    "Arrival",
    "DisplayNames",
    "FileCache",
    "FileOutput",
    "FileToFetch",
    "Form",
    "FormButton",
    "FormChoice",
    "FormField",
    "FormValue",
    "GetObjectResponse",
    "Masks",
    "Modality",
    "NotARequestError",
    "ParentMentions",
    "QueueClient",
    "QueuedRequest",
    "ReplyEvent",
    "ReplyRenderer",
    "RotatingChatStream",
    "S3Client",
    "S3FileCache",
    "S3PausedRuns",
    "TextDelta",
    "Thinking",
    "ToolResult",
    "ToolUse",
    "__version__",
    "add_request",
    "answer_queued_message",
    "apply_history_cut",
    "build_form_blocks",
    "build_reply_from_post",
    "build_reply_text",
    "collect_user_ids",
    "compact_to_payload_budget",
    "describe_answer",
    "determine_thread_ts_to_reply",
    "drop_older_replies",
    "fetch_files",
    "file_payload_bytes",
    "find_time_zone",
    "get_replies",
    "history_cut_metadata",
    "is_addressed_to_bot",
    "is_bot_reply",
    "is_post_from_bot",
    "is_post_in_dm",
    "is_post_mentioned",
    "is_retried_request",
    "may_have_gone_through",
    "metadata_bytes",
    "opening_text",
    "parse_file_input_modalities",
    "parse_form",
    "parse_queued_request",
    "pick_display_name",
    "poll_queue",
    "post_opening",
    "queue_region",
    "read_form",
    "replace_form_blocks",
    "reply_payload_bytes",
    "s3_file_cache",
    "scopes_from_header",
    "select_files",
    "send_with_resend",
    "show_form_problems",
    "streamed_reply",
    "tool_chunks",
    "waiting_reaction",
]
