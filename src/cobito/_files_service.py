"""I/O for downloading Slack files and handing them over base64-encoded.

Selection and the retry policy are pure (`cobito._files_logic`); this module
performs the authorized downloads with the bot token, base64-encodes the
content, and has the caller shape each file into what its model is sent. A
caller that keeps copies of the files lends them through `FileCache`.
"""

from __future__ import annotations

import asyncio
import base64
import logging
from collections.abc import Callable
from typing import Protocol

import aiohttp
from slack_sdk.errors import SlackApiError

from cobito._files_logic import (
    MAX_DOWNLOAD_ATTEMPTS,
    FileToFetch,
    expected_content_types,
    is_retryable_status,
    retry_delay_seconds,
)

logger = logging.getLogger(__name__)

PDF_MAGIC_PREFIX = b"%PDF-"


# What one file download is given. `sock_connect` and `sock_read` are the
# limits that judge it: how long the socket may take to open, and how long
# the transfer may go silent. Both bound waiting on a connection that has
# stopped rather than one that is merely slow — how large a file may be is
# `MAX_BYTES_BY_MODALITY`'s to say, and a limit on the download as a whole
# would refuse a video cobito accepts on any line too slow to carry it in
# time. `total` is the backstop above them, for a transfer that trickles
# without ever falling silent: at 120 seconds the largest file accepted,
# 18,750,000 bytes, still arrives on a line holding 1.25 Mbps.
_DOWNLOAD_TIMEOUT = aiohttp.ClientTimeout(total=120, sock_connect=10, sock_read=10)

# How many of a thread's files are downloaded at once. One at a time, a
# thread full of attachments waits on each in turn; all at once opens as
# many connections to Slack's file host as there are files. The host is not
# a Web API method with a documented rate tier, so the number is cobito's
# own: a few in flight bounds the wait by the slowest file rather than the
# sum, without a burst on the host.
MAX_CONCURRENT_DOWNLOADS = 5


class _TransientDownloadError(SlackApiError):
    """A download failure a further attempt could still get past."""


class FileCache(Protocol):
    """
    Copies of Slack files kept by the caller, so a file is downloaded once.

    `fetch_files` consults it only for files whose content cannot change
    (`FileToFetch.editable` false), and hands it only content that passed
    the checks a download goes through, so a copy can be used as is.
    """

    async def get(self, selection: FileToFetch) -> bytes | None:
        """
        Return the kept copy of a file.

        Args:
            selection (FileToFetch): The file.

        Returns:
            bytes | None: The copy, or None to have the file downloaded.
        """
        ...

    def put(self, selection: FileToFetch, content: bytes) -> None:
        """
        Keep a copy of a file just downloaded.

        Returns before the copy is kept, so keeping it does not hold up the
        reply; the cache sees the copy through or drops it.

        Args:
            selection (FileToFetch): The file.
            content (bytes): The file's content.
        """
        ...


async def fetch_files[T](
    selections: list[FileToFetch],
    *,
    bot_token: str,
    build: Callable[[FileToFetch, str], T],
    cache: FileCache | None = None,
) -> dict[str, T]:
    """
    Download the selected Slack files and shape each one for the model.

    A PDF that does not open as one is left out with a warning. Any other
    failure, once the retries are spent, fails the whole call.

    Args:
        selections (list[FileToFetch]): The files to download.
        bot_token (str): The bot token authorizing the downloads.
        build (Callable[[FileToFetch, str], T]): Shapes a downloaded file,
            given as base64, into what the model is sent.
        cache (FileCache | None): Where to look for a file before
            downloading it, and to keep it after.

    Returns:
        dict[str, T]: What `build` made of each file, keyed by Slack file ID.
    """
    if not selections:
        return {}
    slots = asyncio.Semaphore(MAX_CONCURRENT_DOWNLOADS)
    async with aiohttp.ClientSession() as session:

        async def fetch(selection: FileToFetch) -> T | None:
            keeper = None if selection.editable else cache
            if keeper is not None and (kept := await keeper.get(selection)) is not None:
                return build(selection, base64.b64encode(kept).decode("utf-8"))
            async with slots:
                content = await _download_slack_file(
                    session=session,
                    url=selection.url,
                    bot_token=bot_token,
                    expected_content_types=expected_content_types(selection.format),
                )
            if selection.format == "pdf" and not content.startswith(PDF_MAGIC_PREFIX):
                logger.warning(f"Skipped invalid PDF (url: {selection.url})")
                return None
            if keeper is not None:
                keeper.put(selection, content)
            return build(selection, base64.b64encode(content).decode("utf-8"))

        try:
            async with asyncio.TaskGroup() as group:
                tasks = [
                    group.create_task(fetch(selection)) for selection in selections
                ]
        except ExceptionGroup as failures:
            # The downloads are independent, so the first failure is the
            # one the turn fails on; the group adds only that the rest were
            # cancelled with it.
            raise failures.exceptions[0] from None
    return {
        selection.file_id: block
        for selection, task in zip(selections, tasks, strict=True)
        if (block := task.result()) is not None
    }


async def _download_slack_file(
    *,
    session: aiohttp.ClientSession,
    url: str,
    bot_token: str,
    expected_content_types: list[str],
) -> bytes:
    """
    Download one Slack file, retrying the failures a retry could clear.

    A reachability problem — a dropped connection, a timeout, Slack asking
    to slow down or having a bad moment — costs the whole reply otherwise,
    since one unreadable attachment fails the turn. The last attempt's
    error propagates: the file the model was meant to see is missing either
    way, and failing loudly beats answering about a file it never got.

    Args:
        session (aiohttp.ClientSession): The session to download through.
        url (str): The file's private download URL.
        bot_token (str): The bot token authorizing the download.
        expected_content_types (list[str]): The Content-Type values the
            file's format may legitimately arrive as.

    Returns:
        bytes: The file's raw content.

    Raises:
        SlackApiError: If the download fails for good, or keeps failing.
    """

    async def read() -> bytes:
        return await _read_slack_file(
            session=session,
            url=url,
            bot_token=bot_token,
            expected_content_types=expected_content_types,
        )

    for attempt in range(1, MAX_DOWNLOAD_ATTEMPTS):
        try:
            return await read()
        except _TransientDownloadError:
            delay = retry_delay_seconds(attempt)
            logger.warning(
                "Retrying a Slack file download in %ss (attempt %s of %s, url: %s)",
                delay,
                attempt + 1,
                MAX_DOWNLOAD_ATTEMPTS,
                url,
                exc_info=True,
            )
            await asyncio.sleep(delay)
    return await read()


async def _read_slack_file(
    *,
    session: aiohttp.ClientSession,
    url: str,
    bot_token: str,
    expected_content_types: list[str],
) -> bytes:
    try:
        async with session.get(
            url,
            headers={"Authorization": f"Bearer {bot_token}"},
            timeout=_DOWNLOAD_TIMEOUT,
        ) as response:
            if response.status != 200:
                message = f"Request to {url} failed with status code {response.status}"
                if is_retryable_status(response.status):
                    raise _TransientDownloadError(message, response)
                raise SlackApiError(message, response)
            content_type = response.headers.get("Content-Type", "")
            if content_type.startswith("text/html"):
                raise SlackApiError(
                    f"You don't have the permission to download this file: {url}",
                    response,
                )
            # Slack may append parameters (e.g. "; charset=utf-8") to text types.
            mime_type = content_type.split(";")[0].strip()
            if mime_type not in expected_content_types:
                raise SlackApiError(
                    f"The responded content-type is not expected: {content_type}",
                    response,
                )
            return await response.read()
    except (aiohttp.ClientError, TimeoutError) as error:
        # The connection never carried a response to judge, which is the
        # kind of failure that most often clears on its own.
        message = f"Request to {url} failed: {error}"
        raise _TransientDownloadError(message, None) from error
