from __future__ import annotations

import base64
from itertools import product

from cobito._download_logic import (
    download_headers,
    download_refusal,
    expected_content_types,
    files_as_base64,
    first_failure,
    is_broken,
    is_retryable_status,
    retry_delay_seconds,
    unreachable_message,
)
from cobito._files_logic import CONVERSE_FORMATS, FileToFetch


def test_a_download_may_come_as_its_formats_types_or_as_slack_serves_some():
    # A PDF as plain bytes, and an HTML snippet, which is listed as text.
    served = {"pdf": ["binary/octet-stream"], "txt": ["application/force-download"]}
    for name, (_, mime_types) in CONVERSE_FORMATS.items():
        expected = expected_content_types(name)

        assert expected[: len(mime_types)] == list(mime_types)
        assert expected[len(mime_types) :] == served.get(name, [])
    for name in ("", "PNG", "xyz"):
        assert expected_content_types(name) == []


def test_only_slowing_down_and_server_failures_are_worth_another_attempt():
    retryable = [status for status in range(100, 1000) if is_retryable_status(status)]

    assert retryable == [429, *range(500, 600)]


_URL = "https://files.slack.com/files-pri/T1-F1/report"


_PARAMETERS = ["", ";charset=utf-8", "; charset=utf-8", " ; a=b; c=d"]


def test_a_download_answered_with_a_type_of_its_format_is_the_file():
    for name, parameters in product(CONVERSE_FORMATS, _PARAMETERS):
        expected = expected_content_types(name)
        for mime_type in expected:
            # An HTML page is never the file, even where one was asked for.
            if mime_type != "text/html":
                answered = mime_type + parameters
                assert download_refusal(_URL, 200, answered, expected) is None


def test_a_download_answered_with_anything_else_is_refused_for_good_saying_why():
    others = ["", "application/zip", "image", "image/png2", "x-text/plain"]
    for name, parameters in product(CONVERSE_FORMATS, _PARAMETERS):
        expected = expected_content_types(name)

        page = download_refusal(_URL, 200, "text/html" + parameters, expected)
        assert page is not None
        assert not page.passing
        assert _URL in page.message
        for other in others:
            refusal = download_refusal(_URL, 200, other + parameters, expected)
            assert refusal is not None
            assert not refusal.passing
            assert other + parameters in refusal.message
            # Not being let in is told apart from being given something else.
            assert "permission" in page.message
            assert "permission" not in refusal.message


def test_a_download_of_no_type_is_refused_for_good():
    for name in CONVERSE_FORMATS:
        refusal = download_refusal(_URL, 200, None, expected_content_types(name))
        assert refusal is not None
        assert not refusal.passing


def test_a_download_carries_the_token_as_a_bearer():
    for token in ("xoxb-1", "xoxb-2-ab"):
        assert download_headers(token) == {"Authorization": f"Bearer {token}"}


def test_a_failed_download_is_refused_by_its_status_whatever_it_carries():
    for status, content_type in product(
        range(100, 600), [None, "", "text/html", "image/png"]
    ):
        if status == 200:
            continue
        refusal = download_refusal(_URL, status, content_type, ["image/png"])

        assert refusal is not None
        assert refusal.passing == is_retryable_status(status)
        assert _URL in refusal.message
        assert str(status) in refusal.message


def test_a_download_is_attempted_three_times_at_growing_distance():
    attempts = range(1, 6)
    waits = [retry_delay_seconds(attempt, passing=True) for attempt in attempts]
    assert waits == [0.5, 1, None, None, None]
    # A failure that stays is not tried again.
    assert not any(retry_delay_seconds(attempt, passing=False) for attempt in attempts)


def test_a_download_that_got_no_answer_says_what_happened():
    for error in (TimeoutError(), ConnectionResetError("reset by peer")):
        said = unreachable_message(_URL, error)
        assert _URL in said
        assert type(error).__name__ in said
        assert str(error) in said


def _to_fetch(file_id: str, file_format: str) -> FileToFetch:
    return FileToFetch(
        file_id=file_id,
        url=_URL,
        modality="document",
        format=file_format,
        name=None,
        editable=False,
    )


def test_only_a_pdf_is_looked_into_and_starts_as_one():
    contents = {b"%PDF-1.7\n": True, b"<html>": False, b"": False, b" %PDF-": False}
    for file_format in ("pdf", "png", "docx", "mp4"):
        for content, opens in contents.items():
            broken = is_broken(_to_fetch("F1", file_format), content)
            assert broken == (file_format == "pdf" and not opens)


def test_each_file_is_written_from_its_content_and_one_without_is_left_out():
    contents = (b"", b"one", b"\x00\xff", None)
    for count in range(4):
        files = [_to_fetch(f"F{n}", "png") for n in range(count)]
        for given in product(contents, repeat=count):
            written = files_as_base64(zip(files, given, strict=True))
            assert [(file, base64.b64decode(data)) for file, data in written] == [
                (file, content)
                for file, content in zip(files, given, strict=True)
                if content is not None
            ]


def test_the_first_failure_is_picked_however_deep_it_is_wrapped():
    first, other = TimeoutError(), RuntimeError("x")
    for depth, others in product(range(4), ([], [other], [other, other])):
        failures = ExceptionGroup("unhandled errors", [first, *others])
        for _ in range(depth):
            failures = ExceptionGroup("unhandled errors", [failures, other])
        assert first_failure(failures) is first
