"""Pure logic for choosing which files of a Slack thread the model is given.

It only looks at what Slack says of each file; `cobito._files_service`
downloads the chosen ones. The formats, counts, and sizes are Amazon Bedrock
Converse's, the strictest common ground among the models an agent bot is
likely to call.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from typing import Literal
from urllib.parse import urlsplit

from cobito._events_logic import is_own_post, is_post_from_bot
from cobito._fields_logic import files_of, text_in

Modality = Literal["image", "document", "video"]
# Converse format -> (content-block modality, Slack `mimetype` values that
# identify it). `mpeg` and `mpg` share a MIME type; `mpeg`, listed first, wins.
CONVERSE_FORMATS: dict[str, tuple[Modality, tuple[str, ...]]] = {
    "png": ("image", ("image/png",)),
    "jpeg": ("image", ("image/jpeg",)),
    "gif": ("image", ("image/gif",)),
    "webp": ("image", ("image/webp",)),
    "pdf": ("document", ("application/pdf",)),
    "csv": ("document", ("text/csv",)),
    "doc": ("document", ("application/msword",)),
    "docx": (
        "document",
        ("application/vnd.openxmlformats-officedocument.wordprocessingml.document",),
    ),
    "xls": ("document", ("application/vnd.ms-excel",)),
    "xlsx": (
        "document",
        ("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",),
    ),
    "html": ("document", ("text/html",)),
    "txt": ("document", ("text/plain",)),
    "md": ("document", ("text/markdown",)),
    "mkv": ("video", ("video/x-matroska",)),
    "mov": ("video", ("video/quicktime",)),
    "mp4": ("video", ("video/mp4",)),
    "webm": ("video", ("video/webm",)),
    "flv": ("video", ("video/x-flv",)),
    "mpeg": ("video", ("video/mpeg",)),
    "mpg": ("video", ("video/mpeg",)),
    "wmv": ("video", ("video/x-ms-wmv",)),
    "three_gp": ("video", ("video/3gpp",)),
}
# The modality names FILE_INPUT_MODALITIES accepts; looking a token up here
# narrows it from str to Modality.
_MODALITY_BY_NAME: dict[str, Modality] = {
    "image": "image",
    "document": "document",
    "video": "video",
}
# Per-request block counts; recent replies win the slots. Only the document
# count is Converse's own ("You can't include more than 5 documents in a
# request"). The video count is Nova's, which refuses a second video. The
# image count is the ceiling Bedrock documents rather than one that is
# enforced — a 21st image is accepted — so 20 is where cobito stops on its own.
MAX_SLOTS_BY_MODALITY: dict[Modality, int] = {"image": 20, "document": 5, "video": 1}
# Per-file size limits, checked against Slack `size` metadata before download.
# Each is the largest raw size its boundary still accepts, and the three come
# from three places that count in three different units (measured 2026-08-26,
# nova-lite and claude-haiku-4-5):
#   image     Anthropic models cap the base64 form at 5 MiB, so 3,932,160 raw
#             bytes encode to exactly the limit. Converse does not check an
#             image's size itself; Nova takes far larger ones.
#   document  Converse's own cap, on the raw bytes, and 4.5 MB means
#             4,500,000: one byte more is rejected.
#   video     Nova caps the base64 form at 25,000,000, so 18,750,000 raw bytes
#             encode to exactly the limit.
MAX_BYTES_BY_MODALITY: dict[Modality, int] = {
    "image": 3_932_160,
    "document": 4_500_000,
    "video": 18_750_000,
}
# The host Slack serves the files it keeps from, and so the only one a
# download may send the bot token to.
_FILE_HOST = "files.slack.com"


def parse_file_input_modalities(value: str) -> tuple[Modality, ...] | ValueError:
    """
    Parse the FILE_INPUT_MODALITIES environment variable (CSV of modalities).

    Tokens are case-insensitive; blanks and duplicates are dropped. An empty
    value disables file input entirely.

    Args:
        value (str): The raw CSV value, e.g. ``"image,document"``.

    Returns:
        tuple[Modality, ...] | ValueError: The allowed modalities, in input
            order; or the error, returned rather than raised, when the value
            names anything other than a Converse content-block modality
            (image, document, video).
    """
    modalities: list[Modality] = []
    for token in value.split(","):
        name = token.strip().lower()
        if not name:
            continue
        modality = _MODALITY_BY_NAME.get(name)
        if modality is None:
            supported = ", ".join(_MODALITY_BY_NAME)
            return ValueError(
                f"FILE_INPUT_MODALITIES contains an unsupported modality "
                f"{name!r} (supported: {supported})"
            )
        if modality not in modalities:
            modalities.append(modality)
    return tuple(modalities)


@dataclass(frozen=True)
class FileToFetch:
    """A Slack file selected for download."""

    file_id: str
    url: str
    modality: Modality
    format: str
    name: str | None
    # Whether the file's content can change while its ID stays the same, as
    # a snippet's does when someone edits it. Slack gives an edited file no
    # new ID, timestamp, or validator header, so nothing tells a kept copy
    # of it from a stale one.
    editable: bool


def select_files_to_fetch(
    replies: list[dict],
    *,
    bot_user_id: str | None,
    allowed_modalities: Collection[Modality],
    max_slots_by_modality: Mapping[Modality, int],
    max_bytes_by_modality: Mapping[Modality, int],
) -> list[FileToFetch]:
    """
    Select which Slack files to download for the model.

    Only files posted by humans count (bot posts are excluded). Each modality
    (image / document / video) fills at most its slots, preferring the most
    recent replies so old attachments fall off first. Files kept outside
    Slack, whose MIME type maps to no allowed modality, or whose size is
    missing, zero, or past the modality's ceiling, are skipped
    without consuming a slot. The slots and ceilings are
    `MAX_SLOTS_BY_MODALITY` and `MAX_BYTES_BY_MODALITY`, which say where each
    of them comes from.

    A file that several replies carry takes a slot in each that has one
    left, since it is attached to each, and is listed once.

    What the selection adds up to is not bounded here; the caller trims the
    thread to one request once the text is counted with it.

    Args:
        replies (list[dict]): Slack replies in chronological order.
        bot_user_id (str | None): The bot's own user ID.
        allowed_modalities (Collection[Modality]): The allowed modalities.
        max_slots_by_modality (Mapping[Modality, int]): Per-modality slot
            limits.
        max_bytes_by_modality (Mapping[Modality, int]): Per-modality file
            size limits in bytes.

    Returns:
        list[FileToFetch]: The files to download.
    """
    selected: dict[str, FileToFetch] = {}
    used_slots: Counter[Modality] = Counter()
    for file in _files_from_people(replies, bot_user_id):
        selection = _select_file(
            file,
            allowed_modalities=allowed_modalities,
            max_bytes_by_modality=max_bytes_by_modality,
        )
        if selection is None:
            continue
        modality = selection.modality
        if used_slots[modality] < max_slots_by_modality.get(modality, 0):
            used_slots[modality] += 1
            selected.setdefault(selection.file_id, selection)
    return list(selected.values())


def _files_from_people(replies: list[dict], bot_user_id: str | None) -> list[dict]:
    """List the files people posted, those of the newest reply first."""
    return [
        file
        for reply in reversed(replies)
        if not is_post_from_bot(reply) and not is_own_post(bot_user_id, reply)
        for file in files_of(reply)
    ]


def _select_file(
    file: dict,
    *,
    allowed_modalities: Collection[Modality],
    max_bytes_by_modality: Mapping[Modality, int],
) -> FileToFetch | None:
    file_id = text_in(file, "id")
    # A deleted file is listed without a URL, among other things.
    url = text_in(file, "url_private")
    if file_id is None or url is None or not _is_kept_by_slack(file, url):
        return None
    resolved = _resolve_format(file.get("mimetype"), allowed_modalities)
    if resolved is None:
        return None
    file_format, modality = resolved
    max_bytes = max_bytes_by_modality.get(modality, 0)
    # An entry that names no size is skipped here instead of downloaded to
    # find out.
    size = file.get("size")
    if not isinstance(size, int) or not 0 < size <= max_bytes:
        return None
    return FileToFetch(
        file_id=file_id,
        url=url,
        modality=modality,
        format=file_format,
        name=text_in(file, "name"),
        # Only a file Slack marks as not editable is taken as fixed.
        editable=file.get("editable") is not False,
    )


def _is_kept_by_slack(file: Mapping, url: str) -> bool:
    """
    Tell whether a file's URL may be sent the bot token.

    The URL of a file kept outside Slack is whatever the app that shared it
    chose, so it is not looked at: one naming a file on Slack's own host
    would have the bot fetch that file for whoever is in the thread.
    """
    if file.get("is_external") is True or file.get("mode") == "external":
        return False
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    return parts.scheme == "https" and parts.hostname == _FILE_HOST


def _resolve_format(
    mime_type: object, allowed_modalities: Collection[Modality]
) -> tuple[str, Modality] | None:
    for file_format, (modality, mime_types) in CONVERSE_FORMATS.items():
        if modality in allowed_modalities and mime_type in mime_types:
            return file_format, modality
    return None


def select_files(
    replies: list[dict],
    *,
    bot_user_id: str | None,
    bot_scopes: Collection[str] | None,
    allowed_modalities: Collection[Modality],
) -> list[FileToFetch]:
    """
    Choose the files the replies carry, if file input is enabled.

    Nothing is downloaded here: the thread is still to be trimmed to one
    request, and a file that does not survive that is never fetched. The
    counts and sizes are `MAX_SLOTS_BY_MODALITY` and `MAX_BYTES_BY_MODALITY`.

    Args:
        replies (list[dict]): Slack replies in chronological order.
        bot_user_id (str | None): The bot's own user ID.
        bot_scopes (Collection[str] | None): The scopes the bot token was
            granted; without `files:read` nothing is selected.
        allowed_modalities (Collection[Modality]): The modalities to accept;
            empty disables file input.

    Returns:
        list[FileToFetch]: The eligible files.
    """
    if not allowed_modalities:
        return []
    if bot_scopes is None or "files:read" not in bot_scopes:
        return []
    return select_files_to_fetch(
        replies,
        bot_user_id=bot_user_id,
        allowed_modalities=allowed_modalities,
        max_slots_by_modality=MAX_SLOTS_BY_MODALITY,
        max_bytes_by_modality=MAX_BYTES_BY_MODALITY,
    )
