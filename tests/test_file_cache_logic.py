from __future__ import annotations

from dataclasses import replace

import pytest

from cobito._file_cache_logic import (
    cache_for,
    file_content_type,
    file_key,
    is_not_kept,
    s3_error_code,
)
from cobito._files_logic import FileToFetch


def _file(**given: object) -> FileToFetch:
    base = FileToFetch(
        file_id="F1",
        url="https://files.slack.com/files-pri/T1-F1/chart.png",
        modality="image",
        format="png",
        name="chart.png",
        editable=False,
    )
    return replace(base, **given)


class _AwsError(Exception):
    def __init__(self, response: object) -> None:
        super().__init__("failed")
        self.response = response


@pytest.mark.parametrize(
    ("team_id", "selection", "expected"),
    [
        ("T1", _file(file_id="F1", name="chart.png"), "slack-files/T1/F1/chart.png"),
        # Another workspace, and another file of the same name.
        ("T2", _file(file_id="F1", name="chart.png"), "slack-files/T2/F1/chart.png"),
        ("T1", _file(file_id="F2", name="chart.png"), "slack-files/T1/F2/chart.png"),
        (
            "T1",
            _file(file_id="F1", name="月次 レポート.png"),
            "slack-files/T1/F1/月次 レポート.png",
        ),
        ("T1", _file(file_id="F1", name="a/b.png"), "slack-files/T1/F1/a/b.png"),
        # A file without a name is named by its ID.
        ("T1", _file(file_id="F1", name=None), "slack-files/T1/F1/F1"),
        ("T1", _file(file_id="F1", name=""), "slack-files/T1/F1/F1"),
    ],
)
def test_file_key(team_id: str, selection: FileToFetch, expected: str):
    assert file_key(team_id, selection) == expected


@pytest.mark.parametrize(
    ("selection", "expected"),
    [
        (_file(format="png"), "image/png"),
        (_file(format="jpeg"), "image/jpeg"),
        (_file(format="gif"), "image/gif"),
        (_file(format="webp"), "image/webp"),
        (_file(format="pdf"), "application/pdf"),
        (_file(format="csv"), "text/csv"),
        (_file(format="doc"), "application/msword"),
        (
            _file(format="docx"),
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        ),
        (_file(format="xls"), "application/vnd.ms-excel"),
        (
            _file(format="xlsx"),
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        ),
        (_file(format="html"), "text/html"),
        (_file(format="txt"), "text/plain"),
        (_file(format="md"), "text/markdown"),
        (_file(format="mkv"), "video/x-matroska"),
        (_file(format="mov"), "video/quicktime"),
        (_file(format="mp4"), "video/mp4"),
        (_file(format="webm"), "video/webm"),
        (_file(format="flv"), "video/x-flv"),
        (_file(format="mpeg"), "video/mpeg"),
        (_file(format="mpg"), "video/mpeg"),
        (_file(format="wmv"), "video/x-ms-wmv"),
        (_file(format="three_gp"), "video/3gpp"),
        (_file(format="PNG"), "application/octet-stream"),
        (_file(format="xyz"), "application/octet-stream"),
        (_file(format=""), "application/octet-stream"),
    ],
)
def test_file_content_type(selection: FileToFetch, expected: str):
    assert file_content_type(selection) == expected


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (_AwsError({"Error": {"Code": "NoSuchKey"}}), "NoSuchKey"),
        (
            _AwsError(
                {
                    "Error": {"Code": "AccessDenied", "Message": "Access Denied"},
                    "ResponseMetadata": {"HTTPStatusCode": 403},
                }
            ),
            "AccessDenied",
        ),
        # The answer names no error.
        (_AwsError({"Error": {}}), None),
        (_AwsError({"Error": None}), None),
        (_AwsError({"Error": "NoSuchKey"}), None),
        (_AwsError({}), None),
        (_AwsError(None), None),
        (_AwsError("NoSuchKey"), None),
        # There was no answer.
        (TimeoutError(), None),
    ],
)
def test_s3_error_code(error: BaseException, expected: object):
    assert s3_error_code(error) == expected


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (_AwsError({"Error": {"Code": "NoSuchKey"}}), True),
        # What S3 answers for a missing key without s3:ListBucket.
        (_AwsError({"Error": {"Code": "AccessDenied"}}), False),
        (_AwsError({"Error": {"Code": "NoSuchBucket"}}), False),
        (_AwsError({"Error": "NoSuchKey"}), False),
        (_AwsError({}), False),
        (_AwsError("NoSuchKey"), False),
        (TimeoutError(), False),
    ],
)
def test_is_not_kept(error: BaseException, expected: bool):
    assert is_not_kept(error) is expected


@pytest.mark.parametrize(
    ("selection", "cache", "expected"),
    [
        (_file(editable=False), "the cache", "the cache"),
        (_file(editable=False), None, None),
        # A copy would hide what the file is edited to.
        (_file(editable=True), "the cache", None),
        (_file(editable=True), None, None),
    ],
)
def test_cache_for(selection: FileToFetch, cache: str | None, expected: str | None):
    assert cache_for(selection, cache) == expected
