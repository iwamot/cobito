"""What fetching a thread's files gives when one download or S3 call fails.

`fetch_files` runs here as it runs for a reply, with an `S3FileCache` in
front of Slack's file host. The host is a fake answering each file's URL,
and the bucket is a fake that keeps what it is given. Each run fails one of
the calls, at every position and in every way that call can fail, and then
each run fails, once more, each call that failure brought about, such as
the retry of a download.

S3 holds only copies, so no S3 failure may change what the reply is given,
even one that goes on for every later call. A download that fails in a way a
retry could clear is tried again, so it too must give what the reply would
have had. A download that fails for good, or keeps failing past every
attempt, fails the whole call. Whatever happens, the bucket may hold only copies of
files whose content passed the download's checks, and a file whose content
can change is never read from it or kept in it.
"""

from __future__ import annotations

import asyncio
import base64
import time
from collections import Counter
from typing import Self

import aiohttp
import pytest
from footfault import Failure, Patch, Result, check, run
from slack_sdk.errors import SlackApiError

from cobito import _files
from cobito._file_cache import GetObjectResponse, S3FileCache
from cobito._files import fetch_files
from cobito._files_logic import MAX_DOWNLOAD_ATTEMPTS, FileToFetch, file_key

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
FILES = [IMAGE, DOCUMENT, NOT_A_PDF, SNIPPET]
CONTENT = {
    IMAGE.url: ("image/png", b"\x89PNG\r\n\x1a\n image"),
    DOCUMENT.url: ("application/pdf", b"%PDF-1.7 report"),
    NOT_A_PDF.url: ("binary/octet-stream", b"PK\x03\x04 not a pdf"),
    SNIPPET.url: ("text/plain; charset=utf-8", b"notes"),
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


def patches(s3: FakeS3) -> list[Patch]:
    return [
        Patch(
            aiohttp.ClientSession.get,
            fake=download,
            failures=[*PASSING, *REFUSED],
        ),
        Patch(s3.get_object, failures=S3_FAILURES),
        Patch(s3.put_object, failures=S3_FAILURES),
    ]


def build(selection: FileToFetch, data: str) -> tuple[str, bytes]:
    return selection.format, base64.b64decode(data)


@pytest.mark.parametrize("kept", [[], [IMAGE]], ids=["nothing kept", "image kept"])
def test_one_failed_call_gives_the_files_or_fails_and_keeps_only_checked_copies(
    kept: list[FileToFetch], monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(_files, "retry_delay_seconds", lambda _: 0)
    s3 = FakeS3()
    s3.objects = {
        file_key(TEAM, selection): CONTENT[selection.url][1] for selection in kept
    }

    async def fetch() -> dict[str, tuple[str, bytes]] | SlackApiError:
        cache = S3FileCache(s3, bucket=BUCKET, team_id=TEAM)
        try:
            return await fetch_files(
                FILES, bot_token=BOT_AUTH, build=build, cache=cache
            )
        except SlackApiError as error:
            return error
        finally:
            await cache.settle()

    runs = run(fetch, patches(s3), reset=[s3])
    happy = next(runs)
    given = happy.return_value
    copies = dict(s3.objects)
    assert given == {
        selection.file_id: (selection.format, CONTENT[selection.url][1])
        for selection in FILES
        if selection is not NOT_A_PDF
    }
    assert copies == {
        file_key(TEAM, selection): CONTENT[selection.url][1]
        for selection in FILES
        if not selection.editable and selection is not NOT_A_PDF
    }
    downloaded = [
        str(call.args[1]) for call in happy.calls(to=aiohttp.ClientSession.get)
    ]
    assert sorted(downloaded) == sorted(
        selection.url for selection in FILES if selection not in kept
    )

    def a_download_failed_past_retrying(result: Result) -> bool:
        failed = result.failed_calls(to=aiohttp.ClientSession.get)
        tries = Counter(call.args[1] for call in failed)
        return any(call.failure in REFUSED for call in failed) or any(
            tried == MAX_DOWNLOAD_ATTEMPTS for tried in tries.values()
        )

    def a_download_that_fails_past_retrying_fails_the_whole_call(
        result: Result,
    ) -> None:
        if a_download_failed_past_retrying(result):
            assert isinstance(result.return_value, SlackApiError)

    def any_other_failure_gives_what_the_reply_would_have_had(result: Result) -> None:
        if not a_download_failed_past_retrying(result):
            assert result.return_value == given

    def the_bucket_holds_only_copies_of_checked_files(result: Result) -> None:
        for key, content in s3.objects.items():
            assert copies.get(key) == content, key

    def every_copy_is_kept_unless_a_put_or_the_whole_call_failed(
        result: Result,
    ) -> None:
        if not result.failed_calls(to=s3.put_object) and not isinstance(
            result.return_value, SlackApiError
        ):
            assert s3.objects == copies

    def a_file_whose_content_can_change_never_reaches_the_bucket(
        result: Result,
    ) -> None:
        snippet = file_key(TEAM, SNIPPET)
        for call in result.calls():
            assert call.kwargs.get("Key") != snippet

    check(
        runs,
        a_download_that_fails_past_retrying_fails_the_whole_call,
        any_other_failure_gives_what_the_reply_would_have_had,
        the_bucket_holds_only_copies_of_checked_files,
        every_copy_is_kept_unless_a_put_or_the_whole_call_failed,
        a_file_whose_content_can_change_never_reaches_the_bucket,
    )


class SlowS3(FakeS3):
    """A bucket that takes a while to keep what it is given."""

    def put_object(self, **kwargs: str | bytes) -> object:
        time.sleep(0.05)
        return super().put_object(**kwargs)


def test_settling_waits_for_the_copies_being_kept():
    s3 = SlowS3()

    async def keep() -> dict[str, bytes]:
        cache = S3FileCache(s3, bucket=BUCKET, team_id=TEAM)
        cache.put(IMAGE, b"image")
        await cache.settle()
        # Read while the loop still runs: once it ends, it waits for the
        # thread the copy is kept on.
        return dict(s3.objects)

    assert asyncio.run(keep()) == {file_key(TEAM, IMAGE): b"image"}
