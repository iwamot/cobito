"""Downloading Slack files with the bot token, a few at a time.

Which files, when to try again, and what each comes to for the model are
decided in `cobito._files_logic` and `cobito._download_logic`. A caller that
keeps copies of the files lends them through `FileCache`.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from typing import Protocol

import aiohttp
from slack_sdk.errors import SlackApiError

from cobito._download_logic import (
    MAX_DOWNLOAD_ATTEMPTS,
    download_headers,
    download_refusal,
    expected_content_types,
    files_as_base64,
    first_failure,
    is_broken,
    retry_delay_seconds,
    unreachable_message,
)
from cobito._file_cache_logic import cache_for
from cobito._files_logic import FileToFetch

logger = logging.getLogger(__name__)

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


class _DownloadError(SlackApiError):
    """A failed download, telling whether another attempt could get past it."""

    def __init__(
        self, message: str, response: aiohttp.ClientResponse | None, *, passing: bool
    ) -> None:
        super().__init__(message, response)
        self.passing = passing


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
    contents = await _fetch_all(selections, bot_token=bot_token, cache=cache)
    files = files_as_base64(zip(selections, contents, strict=True))
    return {file.file_id: build(file, data_base64) for file, data_base64 in files}


async def _fetch_all(
    selections: list[FileToFetch], *, bot_token: str, cache: FileCache | None
) -> list[bytes | None]:
    """Give what each file holds, None for one to be left out; stop at a failure."""
    slots = asyncio.Semaphore(MAX_CONCURRENT_DOWNLOADS)
    try:
        async with aiohttp.ClientSession() as session, asyncio.TaskGroup() as group:
            tasks = [
                group.create_task(
                    _fetch_file(
                        selection,
                        session=session,
                        slots=slots,
                        bot_token=bot_token,
                        cache=cache_for(selection, cache),
                    )
                )
                for selection in selections
            ]
    except ExceptionGroup as failures:
        # The downloads are independent, so the first failure is the one the
        # turn fails on; the group adds only that the rest were cancelled with
        # it. What caused the failure stays on it.
        failure = first_failure(failures)
        raise failure from failure.__cause__
    return [task.result() for task in tasks]


async def _fetch_file(
    selection: FileToFetch,
    *,
    session: aiohttp.ClientSession,
    slots: asyncio.Semaphore,
    bot_token: str,
    cache: FileCache | None,
) -> bytes | None:
    """
    Give what a file holds, from the copy kept of it if there is one.

    Args:
        selection (FileToFetch): The file.
        session (aiohttp.ClientSession): The session to download through.
        slots (asyncio.Semaphore): What a download waits its turn on.
        bot_token (str): The bot token authorizing the download.
        cache (FileCache | None): Where a copy of the file is kept, if it may
            be.

    Returns:
        bytes | None: The content, or None for a file to be left out.
    """
    if cache is None:
        return await _download_checked(
            selection, session=session, slots=slots, bot_token=bot_token
        )
    kept = await cache.get(selection)
    if kept is not None:
        return kept
    content = await _download_checked(
        selection, session=session, slots=slots, bot_token=bot_token
    )
    if content is not None:
        cache.put(selection, content)
    return content


async def _download_checked(
    selection: FileToFetch,
    *,
    session: aiohttp.ClientSession,
    slots: asyncio.Semaphore,
    bot_token: str,
) -> bytes | None:
    """Download a file in its turn; None for one that is not what it is said to be."""
    async with slots:
        content = await _download_slack_file(
            session=session,
            url=selection.url,
            bot_token=bot_token,
            expected_content_types=expected_content_types(selection.format),
        )
    if is_broken(selection, content):
        logger.warning("Skipped invalid PDF (url: %s)", selection.url)
        return None
    return content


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
    attempt = 1
    while True:
        try:
            return await _read_slack_file(
                session=session,
                url=url,
                bot_token=bot_token,
                expected_content_types=expected_content_types,
            )
        except _DownloadError as error:
            delay = retry_delay_seconds(attempt, passing=error.passing)
            if delay is None:
                raise
            logger.warning(
                "Retrying a Slack file download in %ss (failed %s of %s times, url: %s)",
                delay,
                attempt,
                MAX_DOWNLOAD_ATTEMPTS,
                url,
                exc_info=True,
            )
            await asyncio.sleep(delay)
            attempt += 1


async def _read_slack_file(
    *,
    session: aiohttp.ClientSession,
    url: str,
    bot_token: str,
    expected_content_types: list[str],
) -> bytes:
    """Ask Slack for a file once, and take the answer only if it is the file."""
    try:
        async with session.get(
            url,
            headers=download_headers(bot_token),
            timeout=_DOWNLOAD_TIMEOUT,
        ) as response:
            refusal = download_refusal(
                url,
                response.status,
                response.headers.get("Content-Type"),
                expected_content_types,
            )
            if refusal is not None:
                raise _DownloadError(refusal.message, response, passing=refusal.passing)
            return await response.read()
    except (aiohttp.ClientError, TimeoutError) as error:
        # The connection never carried a whole response, which is the kind
        # of failure that most often clears on its own.
        raise _DownloadError(
            unreachable_message(url, error), None, passing=True
        ) from error
