"""Pure logic for deciding which Slack files to fetch, and how to retry.

The actual download is I/O (`cobito._files_service`); this module only inspects
Slack file metadata, applies the allowed modalities, and judges a failed
download's worth of another attempt, so it can be covered by
fixture-driven tests. Shaping a downloaded file into what the model is sent
is the caller's, since that differs by how the model is called.

The formats, counts, and sizes are Amazon Bedrock Converse's, the strictest
common ground among the models an agent bot is likely to call.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from dataclasses import dataclass
from typing import Literal
from urllib.parse import urlsplit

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

# Slack sometimes serves PDFs as a generic binary stream. It lists an HTML
# file as text/plain, and serves one it keeps as a snippet as a forced download.
_EXTRA_CONTENT_TYPES: dict[str, tuple[str, ...]] = {
    "pdf": ("binary/octet-stream",),
    "txt": ("application/force-download",),
}

# How many times a single file download is attempted before the reply gives
# up, and how long the first retry waits. A blip on the way to Slack's file
# host would otherwise cost the whole reply, since one unreadable attachment
# fails the turn.
MAX_DOWNLOAD_ATTEMPTS = 3
_FIRST_RETRY_DELAY_SECONDS = 0.5

# The host Slack serves the files it keeps from, and so the only one a
# download may send the bot token to.
_FILE_HOST = "files.slack.com"


def parse_file_input_modalities(value: str) -> tuple[Modality, ...]:
    """
    Parse the FILE_INPUT_MODALITIES environment variable (CSV of modalities).

    Tokens are case-insensitive; blanks and duplicates are dropped. An empty
    value disables file input entirely.

    Args:
        value (str): The raw CSV value, e.g. ``"image,document"``.

    Returns:
        tuple[Modality, ...]: The allowed modalities, in input order.

    Raises:
        ValueError: If the value names anything other than a Converse
            content-block modality (image, document, video).
    """
    modalities: list[Modality] = []
    for token in value.split(","):
        name = token.strip().lower()
        if not name:
            continue
        modality = _MODALITY_BY_NAME.get(name)
        if modality is None:
            supported = ", ".join(_MODALITY_BY_NAME)
            raise ValueError(
                f"FILE_INPUT_MODALITIES contains an unsupported modality "
                f"{name!r} (supported: {supported})"
            )
        if modality not in modalities:
            modalities.append(modality)
    return tuple(modalities)


def expected_content_types(file_format: str) -> list[str]:
    """
    List the Content-Type values a download of this format may respond with.

    Args:
        file_format (str): A Converse format from `CONVERSE_FORMATS`.

    Returns:
        list[str]: The acceptable Content-Type values.
    """
    _, mime_types = CONVERSE_FORMATS[file_format]
    return [*mime_types, *_EXTRA_CONTENT_TYPES.get(file_format, ())]


def is_retryable_status(status: int) -> bool:
    """
    Judge whether a failed download's status is worth another attempt.

    Args:
        status (int): The response status of a failed download.

    Returns:
        bool: True for 429 and the 5xx range — Slack asking to slow down, or
            a bad moment on its side, both of which pass. False for anything
            else: a file the bot may not read answers 403 however often it
            is asked.
    """
    return status == 429 or 500 <= status < 600


@dataclass(frozen=True)
class Refusal:
    """Why what a download was answered with is not the file."""

    message: str
    # Whether another attempt could still get the file.
    passing: bool


def download_refusal(
    url: str, status: int, content_type: str, expected: Collection[str]
) -> Refusal | None:
    """
    Judge whether a download was answered with something else than the file.

    An HTML page is Slack's sign-in page, whatever was expected: it is what
    a bot that may not read the file is sent.

    Args:
        url (str): The file's private download URL.
        status (int): The response's status.
        content_type (str): The response's Content-Type header, empty when
            it has none.
        expected (Collection[str]): The Content-Type values the file's
            format may arrive as (see `expected_content_types`).

    Returns:
        Refusal | None: Why the response is not the file, or None when it is.
    """
    if status != 200:
        return Refusal(
            f"Request to {url} failed with status code {status}",
            passing=is_retryable_status(status),
        )
    if content_type.startswith("text/html"):
        return Refusal(
            f"You don't have the permission to download this file: {url}",
            passing=False,
        )
    # Slack may append parameters (e.g. "; charset=utf-8") to text types.
    mime_type = content_type.split(";")[0].strip()
    if mime_type not in expected:
        return Refusal(
            f"The responded content-type is not expected: {content_type}",
            passing=False,
        )
    return None


def retry_delay_seconds(attempt: int) -> float:
    """
    Say how long to wait after a failed attempt before making the next one.

    The delay doubles per attempt, so a file host having a bad moment gets
    progressively more room instead of a burst of identical retries.

    Args:
        attempt (int): The number of the attempt that just failed, counting
            from 1.

    Returns:
        float: The seconds to wait before the next attempt.
    """
    return _FIRST_RETRY_DELAY_SECONDS * 2 ** (attempt - 1)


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
    missing, unreadable, zero, or past the modality's ceiling, are skipped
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
    selected: list[FileToFetch] = []
    used_slots: dict[Modality, int] = {"image": 0, "document": 0, "video": 0}
    for reply in reversed(replies):
        if reply.get("bot_id") is not None:
            continue
        if bot_user_id is not None and reply.get("user") == bot_user_id:
            continue
        files = reply.get("files")
        if not isinstance(files, list):
            continue
        for file in files:
            selection = _select_file(
                file,
                allowed_modalities=allowed_modalities,
                max_bytes_by_modality=max_bytes_by_modality,
            )
            if selection is None:
                continue
            used = used_slots[selection.modality]
            if used >= max_slots_by_modality.get(selection.modality, 0):
                continue
            used_slots[selection.modality] = used + 1
            if selection.file_id not in {s.file_id for s in selected}:
                selected.append(selection)
    return selected


def _select_file(
    file: object,
    *,
    allowed_modalities: Collection[Modality],
    max_bytes_by_modality: Mapping[Modality, int],
) -> FileToFetch | None:
    if not isinstance(file, dict):
        return None
    file_id = file.get("id")
    url = file.get("url_private")
    if not isinstance(file_id, str) or not isinstance(url, str):
        return None
    if not _is_kept_by_slack(file, url):
        return None
    resolved = _resolve_format(file.get("mimetype"), allowed_modalities)
    if resolved is None:
        return None
    file_format, modality = resolved
    size = file.get("size")
    max_bytes = max_bytes_by_modality.get(modality, 0)
    # `size` is Slack's metadata rather than the file, and it is not always
    # a number to compare: an entry that names no size, or names something
    # other than an integer, is skipped here instead of downloaded to find
    # out. Zero is skipped with it, though neither upload path produces one —
    # the Slack client refuses to attach an empty file, and
    # files.getUploadURLExternal answers a length of 0 with missing_argument.
    if not isinstance(size, int) or not 0 < size <= max_bytes:
        return None
    name = file.get("name")
    return FileToFetch(
        file_id=file_id,
        url=url,
        modality=modality,
        format=file_format,
        name=name if isinstance(name, str) else None,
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
    parts = urlsplit(url)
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


# The one prefix an `S3FileCache` keeps files under, for its permissions to
# name. It says where the files come from, so it can sit beside an app's own
# prefixes in a shared bucket.
FILE_KEY_PREFIX = "slack-files/"


def file_key(team_id: str, selection: FileToFetch) -> str:
    """
    Name the object a Slack file is kept as.

    The key starts with the workspace, so permissions can be narrowed to
    one, and ends with the file's name, so whoever is later handed the
    object can tell its type from it; the file ID keeps two files of the
    same name apart.

    Args:
        team_id (str): The workspace the file belongs to.
        selection (FileToFetch): The file.

    Returns:
        str: The object's key.
    """
    name = selection.name or selection.file_id
    return f"{FILE_KEY_PREFIX}{team_id}/{selection.file_id}/{name}"


def file_content_type(selection: FileToFetch) -> str:
    """
    Name the media type a kept file is served as.

    Args:
        selection (FileToFetch): The file.

    Returns:
        str: The file's MIME type.
    """
    _, mime_types = CONVERSE_FORMATS[selection.format]
    return mime_types[0]


def s3_error_code(error: BaseException) -> object:
    """
    Read the AWS error code an S3 call failed with.

    A boto3 client raises botocore's ClientError, which carries the code in
    its `response`; this reads it there, so cobito needs no botocore.

    Args:
        error (BaseException): What the call raised.

    Returns:
        object: The code, such as "NoSuchKey", or None for an error that
            carries none.
    """
    response = getattr(error, "response", None)
    if not isinstance(response, dict):
        return None
    details = response.get("Error")
    return details.get("Code") if isinstance(details, dict) else None
