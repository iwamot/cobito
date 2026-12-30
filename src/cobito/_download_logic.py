"""Pure logic for downloading a Slack file: whether what came is the file, and when to try again.

Shaping a file into what the model is sent is the caller's (`build`), since
that differs by how the model is called.
"""

from __future__ import annotations

import base64
from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass

from cobito._files_logic import CONVERSE_FORMATS, FileToFetch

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


def unreachable_message(url: str, error: Exception) -> str:
    """
    Say that a download was cut off, or never got through.

    Args:
        url (str): The URL asked for.
        error (Exception): What the request raised. A timeout says nothing of
            itself, so its kind is named.

    Returns:
        str: What went wrong.
    """
    return f"Request to {url} failed: {error!r}"


def retry_delay_seconds(attempt: int, *, passing: bool) -> float | None:
    """
    Say how long to wait after a failed attempt before making the next one, if any.

    The delay doubles per attempt, so a file host having a bad moment gets
    progressively more room instead of a burst of identical retries.

    Args:
        attempt (int): The number of the attempt that just failed, counting
            from 1.
        passing (bool): Whether the failure may clear on its own.

    Returns:
        float | None: The seconds to wait before the next attempt, or None
            when none is worth it, or that was the last of
            `MAX_DOWNLOAD_ATTEMPTS`.
    """
    if not passing or attempt >= MAX_DOWNLOAD_ATTEMPTS:
        return None
    return _FIRST_RETRY_DELAY_SECONDS * 2 ** (attempt - 1)


PDF_MAGIC_PREFIX = b"%PDF-"


def is_broken(selection: FileToFetch, content: bytes) -> bool:
    """
    Tell whether a file is not what it is said to be.

    Args:
        selection (FileToFetch): The file.
        content (bytes): What was downloaded.

    Returns:
        bool: True for a PDF that does not open as one. Others are not looked
            into.
    """
    return selection.format == "pdf" and not content.startswith(PDF_MAGIC_PREFIX)


def shape_files[T](
    selections: Sequence[FileToFetch],
    contents: Sequence[bytes | None],
    build: Callable[[FileToFetch, str], T],
) -> dict[str, T]:
    """
    Shape each file for the model.

    Args:
        selections (Sequence[FileToFetch]): The files.
        contents (Sequence[bytes | None]): What each holds, or None for one to
            be left out.
        build (Callable[[FileToFetch, str], T]): Shapes a file, given as
            base64, into what the model is sent.

    Returns:
        dict[str, T]: What `build` made of each, by Slack file ID.
    """
    return {
        selection.file_id: build(selection, base64.b64encode(content).decode("ascii"))
        for selection, content in zip(selections, contents, strict=True)
        if content is not None
    }
