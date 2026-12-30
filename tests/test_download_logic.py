from __future__ import annotations

import pytest

from cobito._download_logic import (
    Refusal,
    download_headers,
    download_refusal,
    expected_content_types,
    files_as_base64,
    first_failure,
    is_broken,
    is_retryable_status,
    retry_delay_seconds,
    unreachable,
)
from cobito._files_logic import FileToFetch

URL = "https://files.slack.com/files-pri/T1-F1/report"
PNG = FileToFetch("F1", URL, "image", "png", None, editable=False)
MP4 = FileToFetch("F2", URL, "video", "mp4", None, editable=False)
DOCX = FileToFetch("F3", URL, "document", "docx", None, editable=False)
PDF = FileToFetch("F4", URL, "document", "pdf", None, editable=False)


@pytest.mark.parametrize(
    ("file_format", "expected"),
    [
        ("png", ["image/png"]),
        ("jpeg", ["image/jpeg"]),
        ("gif", ["image/gif"]),
        ("webp", ["image/webp"]),
        # Slack serves some PDFs as plain bytes.
        ("pdf", ["application/pdf", "binary/octet-stream"]),
        ("csv", ["text/csv"]),
        ("doc", ["application/msword"]),
        (
            "docx",
            ["application/vnd.openxmlformats-officedocument.wordprocessingml.document"],
        ),
        ("xls", ["application/vnd.ms-excel"]),
        (
            "xlsx",
            ["application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"],
        ),
        ("html", ["text/html"]),
        # An HTML snippet is listed as text, and served like this.
        ("txt", ["text/plain", "application/force-download"]),
        ("md", ["text/markdown"]),
        ("mkv", ["video/x-matroska"]),
        ("mov", ["video/quicktime"]),
        ("mp4", ["video/mp4"]),
        ("webm", ["video/webm"]),
        ("flv", ["video/x-flv"]),
        ("mpeg", ["video/mpeg"]),
        ("mpg", ["video/mpeg"]),
        ("wmv", ["video/x-ms-wmv"]),
        ("three_gp", ["video/3gpp"]),
        ("PNG", []),
        ("xyz", []),
        ("", []),
    ],
)
def test_expected_content_types(file_format: str, expected: list[str]):
    assert expected_content_types(file_format) == expected


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        (100, False),
        (302, False),
        (403, False),
        (404, False),
        (428, False),
        (429, True),
        (430, False),
        (499, False),
        (500, True),
        (503, True),
        (599, True),
        (600, False),
    ],
)
def test_is_retryable_status(status: int, expected: bool):
    assert is_retryable_status(status) is expected


@pytest.mark.parametrize(
    ("bot_token", "expected"),
    [
        ("xoxb-1", {"Authorization": "Bearer xoxb-1"}),
        ("xoxb-2-ab", {"Authorization": "Bearer xoxb-2-ab"}),
    ],
)
def test_download_headers(bot_token: str, expected: dict[str, str]):
    assert download_headers(bot_token) == expected


@pytest.mark.parametrize(
    ("content_type", "accepted"),
    [
        ("image/png", ["image/png"]),
        ("binary/octet-stream", ["application/pdf", "binary/octet-stream"]),
        ("text/plain;charset=utf-8", ["text/plain"]),
        ("text/plain; charset=utf-8", ["text/plain"]),
        ("text/plain ; a=b; c=d", ["text/plain"]),
    ],
)
def test_download_refusal_of_the_file(content_type: str, accepted: list[str]):
    assert download_refusal(URL, 200, content_type, accepted) is None


@pytest.mark.parametrize(
    ("status", "content_type", "accepted", "expected"),
    [
        # The status decides, whatever comes with it.
        (
            403,
            "image/png",
            ["image/png"],
            Refusal(
                "Request to https://files.slack.com/files-pri/T1-F1/report"
                " failed with status code 403",
                passing=False,
            ),
        ),
        (
            302,
            "text/html",
            ["image/png"],
            Refusal(
                "Request to https://files.slack.com/files-pri/T1-F1/report"
                " failed with status code 302",
                passing=False,
            ),
        ),
        (
            204,
            None,
            ["image/png"],
            Refusal(
                "Request to https://files.slack.com/files-pri/T1-F1/report"
                " failed with status code 204",
                passing=False,
            ),
        ),
        (
            429,
            "",
            ["image/png"],
            Refusal(
                "Request to https://files.slack.com/files-pri/T1-F1/report"
                " failed with status code 429",
                passing=True,
            ),
        ),
        (
            503,
            "text/html",
            ["image/png"],
            Refusal(
                "Request to https://files.slack.com/files-pri/T1-F1/report"
                " failed with status code 503",
                passing=True,
            ),
        ),
        (
            200,
            None,
            ["image/png"],
            Refusal("The response has no content-type", passing=False),
        ),
        # Slack's sign-in page, even where an HTML file was asked for.
        (
            200,
            "text/html",
            ["image/png"],
            Refusal(
                "You don't have the permission to download this file:"
                " https://files.slack.com/files-pri/T1-F1/report",
                passing=False,
            ),
        ),
        (
            200,
            "text/html; charset=utf-8",
            ["text/html"],
            Refusal(
                "You don't have the permission to download this file:"
                " https://files.slack.com/files-pri/T1-F1/report",
                passing=False,
            ),
        ),
        (
            200,
            "application/zip; a=b",
            ["image/png"],
            Refusal(
                "The responded content-type is not expected: application/zip; a=b",
                passing=False,
            ),
        ),
        (
            200,
            "image/png2",
            ["image/png"],
            Refusal(
                "The responded content-type is not expected: image/png2", passing=False
            ),
        ),
        (
            200,
            "image",
            ["image/png"],
            Refusal("The responded content-type is not expected: image", passing=False),
        ),
        (
            200,
            "x-text/plain",
            ["text/plain"],
            Refusal(
                "The responded content-type is not expected: x-text/plain",
                passing=False,
            ),
        ),
        (
            200,
            "",
            ["image/png"],
            Refusal("The responded content-type is not expected: ", passing=False),
        ),
        (
            200,
            ";charset=utf-8",
            ["text/plain"],
            Refusal(
                "The responded content-type is not expected: ;charset=utf-8",
                passing=False,
            ),
        ),
    ],
)
def test_download_refusal(
    status: int, content_type: str | None, accepted: list[str], expected: Refusal
):
    assert download_refusal(URL, status, content_type, accepted) == expected


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        # A timeout says nothing of itself.
        (
            TimeoutError(),
            Refusal(
                "Request to https://files.slack.com/files-pri/T1-F1/report"
                " failed: TimeoutError()",
                passing=True,
            ),
        ),
        (
            ConnectionResetError("reset by peer"),
            Refusal(
                "Request to https://files.slack.com/files-pri/T1-F1/report"
                " failed: ConnectionResetError('reset by peer')",
                passing=True,
            ),
        ),
    ],
)
def test_unreachable(error: Exception, expected: Refusal):
    assert unreachable(URL, error) == expected


@pytest.mark.parametrize(
    ("attempt", "passing", "expected"),
    [
        (1, True, 0.5),
        (2, True, 1.0),
        # The third attempt is the last.
        (3, True, None),
        (4, True, None),
        (1, False, None),
        (2, False, None),
        (3, False, None),
    ],
)
def test_retry_delay_seconds(attempt: int, passing: bool, expected: float | None):
    assert retry_delay_seconds(attempt, passing=passing) == expected


@pytest.mark.parametrize(
    ("selection", "content", "expected"),
    [
        (PDF, b"%PDF-1.7\n", False),
        (PDF, b"%PDF-", False),
        (PDF, b"%PDF", True),
        (PDF, b" %PDF-", True),
        (PDF, b"<html>", True),
        (PDF, b"", True),
        # Others are not looked into.
        (PNG, b"<html>", False),
        (DOCX, b"", False),
        (MP4, b"%PDF-1.7\n", False),
    ],
)
def test_is_broken(selection: FileToFetch, content: bytes, expected: bool):
    assert is_broken(selection, content) is expected


@pytest.mark.parametrize(
    ("downloads", "expected"),
    [
        ([], []),
        ([(PNG, b"one")], [(PNG, "b25l")]),
        ([(PNG, b"")], [(PNG, "")]),
        ([(PNG, b"\x00\xff")], [(PNG, "AP8=")]),
        ([(PNG, None)], []),
        (
            [(PDF, b"one"), (DOCX, None), (PNG, b"two")],
            [(PDF, "b25l"), (PNG, "dHdv")],
        ),
    ],
)
def test_files_as_base64(
    downloads: list[tuple[FileToFetch, bytes | None]],
    expected: list[tuple[FileToFetch, str]],
):
    assert files_as_base64(downloads) == expected


FIRST = TimeoutError()
OTHER = RuntimeError("x")


@pytest.mark.parametrize(
    "failures",
    [
        ExceptionGroup("one", [FIRST]),
        ExceptionGroup("two", [FIRST, OTHER]),
        ExceptionGroup("wrapped", [ExceptionGroup("in", [FIRST, OTHER]), OTHER]),
        ExceptionGroup(
            "deeper", [ExceptionGroup("in", [ExceptionGroup("in", [FIRST])]), OTHER]
        ),
        ExceptionGroup("a group after it", [FIRST, ExceptionGroup("in", [OTHER])]),
    ],
)
def test_first_failure(failures: ExceptionGroup):
    assert first_failure(failures) is FIRST
