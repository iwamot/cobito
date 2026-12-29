"""What fetching a thread's files gives when a download fails.

Slack's file host is a fake answering each file's URL. A download that fails
in a way a retry could clear is tried again; one that fails for good, or
keeps failing past every attempt, fails the whole call. Copies are kept only
of files whose content passed the download's checks, and never of a file
whose content can change.
"""

from __future__ import annotations

import asyncio
import base64
from collections import Counter
from typing import Self

import aiohttp
import pytest
from footfault import Failure, Patch, Result, check, run
from slack_sdk.errors import SlackApiError

from cobito import _files_service
from cobito._file_cache_service import GetObjectResponse
from cobito._files_logic import MAX_DOWNLOAD_ATTEMPTS, FileToFetch
from cobito._files_service import (
    _download_slack_file,
    _read_slack_file,
    _TransientDownloadError,
    fetch_files,
)

TEAM = "T0AAA0001"
BUCKET = "files"
# The file host is a fake, so any bot token does.
BOT_AUTH = "xoxb-test"
HOST = "https://files.slack.com/files-pri/T0AAA0001-"

IMAGE = FileToFetch(
    file_id="F0IMAGE01",
    url=f"{HOST}F0IMAGE01/photo.png",
    modality="image",
    format="png",
    name="photo.png",
    editable=False,
)
DOCUMENT = FileToFetch(
    file_id="F0DOCUM01",
    url=f"{HOST}F0DOCUM01/report.pdf",
    modality="document",
    format="pdf",
    name="report.pdf",
    editable=False,
)
# Named a PDF, but its content does not open as one, so it is left out.
NOT_A_PDF = FileToFetch(
    file_id="F0BROKE01",
    url=f"{HOST}F0BROKE01/scan.pdf",
    modality="document",
    format="pdf",
    name="scan.pdf",
    editable=False,
)
SNIPPET = FileToFetch(
    file_id="F0SNIPP01",
    url=f"{HOST}F0SNIPP01/notes.txt",
    modality="document",
    format="txt",
    name="notes.txt",
    editable=True,
)
# Slack lists an HTML snippet as text, and serves it as a forced download.
PAGE = FileToFetch(
    file_id="F0PAGES01",
    url=f"{HOST}F0PAGES01/page.html",
    modality="document",
    format="txt",
    name="page.html",
    editable=True,
)
FILES = [IMAGE, DOCUMENT, NOT_A_PDF, SNIPPET, PAGE]
CONTENT = {
    IMAGE.url: ("image/png", b"\x89PNG\r\n\x1a\n image"),
    DOCUMENT.url: ("application/pdf", b"%PDF-1.7 report"),
    NOT_A_PDF.url: ("binary/octet-stream", b"PK\x03\x04 not a pdf"),
    SNIPPET.url: ("text/plain; charset=utf-8", b"notes"),
    PAGE.url: ("application/force-download", b"<p>page</p>"),
}


class Response:
    """What the file host answers one download with."""

    def __init__(self, status: int, content_type: str, content: bytes) -> None:
        self.status = status
        self.headers = {"Content-Type": content_type}
        self._content = content

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *_: object) -> None:
        return None

    async def read(self) -> bytes:
        return self._content


def download(
    _session: aiohttp.ClientSession, url: str, *, headers: dict[str, str], **_: object
) -> Response:
    """Answer a download as Slack's file host does."""
    if headers.get("Authorization") != f"Bearer {BOT_AUTH}":
        return Response(200, "text/html", b"sign in")
    content_type, content = CONTENT[url]
    return Response(200, content_type, content)


class S3Error(Exception):
    """An S3 call's failure, carrying its code as botocore's ClientError does."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.response = {"Error": {"Code": code}}


class Body:
    def __init__(self, content: bytes) -> None:
        self._content = content

    def read(self) -> bytes:
        return self._content


class FakeS3:
    """A bucket that keeps what it is given."""

    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}

    def get_object(self, **kwargs: str) -> GetObjectResponse:
        content = self.objects.get(kwargs["Key"])
        if content is None:
            raise S3Error("NoSuchKey")
        return {"Body": Body(content)}

    def put_object(self, **kwargs: str | bytes) -> object:
        content = kwargs["Body"]
        assert isinstance(content, bytes)
        self.objects[str(kwargs["Key"])] = content
        return {}


def answer_with(status: int, content_type: str = "text/plain") -> Failure:
    return Failure(
        Response(status, content_type, b""), label=f"{status} {content_type}"
    )


# How a download fails in a way another attempt could clear: the connection
# fails or goes silent, Slack asks to slow down, or it has a bad moment.
PASSING = [
    Failure(aiohttp.ClientConnectionError("connection reset")),
    Failure(TimeoutError()),
    answer_with(429),
    answer_with(503),
]
# How a download fails for good: the bot may not read the file, or Slack
# answers with its sign-in page, or with something else than the file.
REFUSED = [
    answer_with(403),
    answer_with(200, "text/html"),
    answer_with(200, "application/zip"),
]
# How an S3 call fails: the bucket refuses it, or it cannot be reached.
S3_FAILURES = [
    Failure(S3Error("AccessDenied")),
    Failure(ConnectionError("endpoint unreachable")),
]


class Copies:
    """A cache that keeps in memory what it is given."""

    def __init__(self, kept: list[FileToFetch]) -> None:
        self.content = {f.file_id: CONTENT[f.url][1] for f in kept}

    async def get(self, selection: FileToFetch) -> bytes | None:
        return self.content.get(selection.file_id)

    def put(self, selection: FileToFetch, content: bytes) -> None:
        self.content[selection.file_id] = content


def build(selection: FileToFetch, data: str) -> tuple[str, bytes]:
    return selection.format, base64.b64decode(data)


def failed_for_good(result: Result) -> bool:
    """Whether a download was refused, or failed at every attempt."""
    failed = result.failed_calls(to=aiohttp.ClientSession.get)
    tries = Counter(call.args[1] for call in failed)
    return any(call.failure in REFUSED for call in failed) or any(
        tried == MAX_DOWNLOAD_ATTEMPTS for tried in tries.values()
    )


@pytest.mark.parametrize("kept", [[], [IMAGE]], ids=["nothing kept", "image kept"])
def test_fetching_gives_the_files_or_raises_and_keeps_only_checked_copies(
    kept: list[FileToFetch], monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(_files_service, "retry_delay_seconds", lambda _: 0)
    cache = Copies(kept)
    runs = run(
        fetch_files,
        args=[FILES],
        kwargs={"bot_token": BOT_AUTH, "build": build, "cache": cache},
        patches=[
            Patch(
                aiohttp.ClientSession.get,
                fake=download,
                failures=[*PASSING, *REFUSED],
            ),
            # A copy that cannot be read is given as none.
            Patch(cache.get, failures=[Failure(None, label="no copy")]),
            Patch(cache.put),
        ],
        reset=[cache],
    )
    happy = next(runs)
    given = happy.return_value
    copies = dict(cache.content)
    assert given == {
        selection.file_id: (selection.format, CONTENT[selection.url][1])
        for selection in FILES
        if selection is not NOT_A_PDF
    }
    assert copies == {f.file_id: CONTENT[f.url][1] for f in (IMAGE, DOCUMENT)}
    downloaded = [
        str(call.args[1]) for call in happy.calls(to=aiohttp.ClientSession.get)
    ]
    assert sorted(downloaded) == sorted(
        selection.url for selection in FILES if selection not in kept
    )

    def a_download_that_fails_past_retrying_fails_the_whole_call(
        result: Result,
    ) -> None:
        if failed_for_good(result):
            assert isinstance(result.raised, SlackApiError)

    def any_other_failure_gives_what_the_reply_would_have_had(result: Result) -> None:
        if not failed_for_good(result):
            assert result.return_value == given
            assert cache.content == copies

    def only_copies_of_checked_files_are_kept(result: Result) -> None:
        for file_id, content in cache.content.items():
            assert copies.get(file_id) == content, file_id

    def a_file_whose_content_can_change_never_reaches_the_cache(
        result: Result,
    ) -> None:
        for call in [*result.calls(to=cache.get), *result.calls(to=cache.put)]:
            assert call.args[0] not in (SNIPPET, PAGE)

    check(
        runs,
        a_download_that_fails_past_retrying_fails_the_whole_call,
        any_other_failure_gives_what_the_reply_would_have_had,
        only_copies_of_checked_files_are_kept,
        a_file_whose_content_can_change_never_reaches_the_cache,
    )


async def closed_session() -> aiohttp.ClientSession:
    """A session to hand over: `get` is replaced, so it opens nothing."""
    session = aiohttp.ClientSession()
    await session.close()
    return session


def asked(session: aiohttp.ClientSession) -> dict[str, object]:
    return {
        "session": session,
        "url": DOCUMENT.url,
        "bot_token": BOT_AUTH,
        "expected_content_types": ["application/pdf"],
    }


def test_a_download_is_tried_again_only_while_that_could_help(
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setattr(_files_service, "retry_delay_seconds", lambda _: 0)
    get = Patch(aiohttp.ClientSession.get, fake=download, failures=[*PASSING, *REFUSED])
    runs = run(_download_slack_file, [get], kwargs=asked(asyncio.run(closed_session())))
    content = next(runs).return_value
    assert content == CONTENT[DOCUMENT.url][1]

    def it_gives_the_file_unless_it_failed_for_good(result: Result[bytes]) -> None:
        if failed_for_good(result):
            assert isinstance(result.raised, SlackApiError)
        else:
            assert result.return_value == content

    def nothing_is_asked_after_a_refusal_or_the_file(result: Result[bytes]) -> None:
        for call in result.calls()[:-1]:
            assert call.failure in PASSING

    check(
        runs,
        it_gives_the_file_unless_it_failed_for_good,
        nothing_is_asked_after_a_refusal_or_the_file,
    )


def test_reading_a_file_tells_a_failure_that_could_clear_from_a_refusal():
    cut_off = Failure(aiohttp.ClientPayloadError("cut off"))
    runs = run(
        _read_slack_file,
        kwargs=asked(asyncio.run(closed_session())),
        patches=[
            Patch(
                aiohttp.ClientSession.get,
                fake=download,
                failures=[*PASSING, *REFUSED],
            ),
            Patch(Response.read, failures=[cut_off]),
        ],
    )
    assert next(runs).return_value == CONTENT[DOCUMENT.url][1]

    def it_raises_and_says_which(result: Result[bytes]) -> None:
        [failure] = result.failures()
        assert isinstance(result.raised, SlackApiError)
        assert isinstance(result.raised, _TransientDownloadError) == (
            failure in [*PASSING, cut_off]
        )

    check(runs, it_raises_and_says_which)
