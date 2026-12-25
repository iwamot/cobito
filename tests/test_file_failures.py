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
from dataclasses import replace
from typing import Self

import aiohttp
import pytest
from footfault import (
    Boundary,
    Case,
    Failure,
    cases,
    check,
    only_when,
    raises,
    restores,
    returns,
)
from slack_sdk.errors import SlackApiError

from cobito import _files
from cobito._file_cache import GetObjectResponse, S3FileCache
from cobito._files import fetch_files
from cobito._files_logic import FileToFetch, file_key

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


def download(_session: aiohttp.ClientSession, url: str, **_: object) -> Response:
    """Answer a download as Slack's file host does."""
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
    return returns(
        f"{status} {content_type}", lambda: Response(status, content_type, b"")
    )


# How a download fails in a way another attempt could clear: the connection
# fails or goes silent, Slack asks to slow down, or it has a bad moment.
PASSING = [
    raises(lambda: aiohttp.ClientConnectionError("connection reset")),
    raises(lambda: TimeoutError()),
    answer_with(429),
    answer_with(503),
]
# The same failures going on for every later download: the file host has
# gone away, or keeps refusing to be hurried.
PASSING_FOR_GOOD = [replace(failure, lasting=True) for failure in PASSING]
# How a download fails for good: the bot may not read the file, or Slack
# answers with its sign-in page.
REFUSED = [answer_with(403), answer_with(200, "text/html")]
# How an S3 call fails: the bucket refuses it, or it cannot be reached.
S3_ONCE = [
    raises(lambda: S3Error("AccessDenied")),
    raises(lambda: ConnectionError("endpoint unreachable")),
]
# The same, once or from then on.
S3_FAILURES = [*S3_ONCE, *(replace(failure, lasting=True) for failure in S3_ONCE)]


def boundaries(s3: FakeS3) -> list[Boundary]:
    return [
        Boundary(
            aiohttp.ClientSession,
            "get",
            answer=download,
            failures=[*PASSING, *PASSING_FOR_GOOD, *REFUSED],
        ),
        Boundary(s3, "get_object", failures=S3_FAILURES),
        Boundary(s3, "put_object", failures=S3_FAILURES),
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

    runs = cases(fetch, boundaries(s3), before=restores(s3), second_failures=True)
    happy = next(runs)
    given = happy.result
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
    downloaded = [str(call.args[1]) for call in happy.calls_to("get")]
    assert sorted(downloaded) == sorted(
        selection.url for selection in FILES if selection not in kept
    )

    def a_download_failed_past_retrying(case: Case) -> bool:
        return any(call.failure not in PASSING for call in case.failed("get"))

    def a_download_that_fails_past_retrying_fails_the_whole_call(case: Case) -> None:
        only_when(a_download_failed_past_retrying(case))
        assert isinstance(case.result, SlackApiError)

    def any_other_failure_gives_what_the_reply_would_have_had(case: Case) -> None:
        only_when(not a_download_failed_past_retrying(case))
        assert case.result == given

    def the_bucket_holds_only_copies_of_checked_files(case: Case) -> None:
        for key, content in s3.objects.items():
            assert copies.get(key) == content, key

    def every_copy_is_kept_unless_a_put_or_the_whole_call_failed(case: Case) -> None:
        only_when(not case.failed("put_object"))
        only_when(not isinstance(case.result, SlackApiError))
        assert s3.objects == copies

    def a_file_whose_content_can_change_never_reaches_the_bucket(case: Case) -> None:
        snippet = file_key(TEAM, SNIPPET)
        for call in case.calls:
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
