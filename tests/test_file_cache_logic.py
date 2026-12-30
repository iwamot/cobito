from __future__ import annotations

from dataclasses import replace
from itertools import product

from cobito._file_cache_logic import (
    FILE_KEY_PREFIX,
    cache_for,
    file_content_type,
    file_key,
    is_not_kept,
    s3_error_code,
)
from cobito._files_logic import CONVERSE_FORMATS, FileToFetch


def _kept(
    name: str | None = "chart.png", file_id: str = "F1", file_format: str = "png"
) -> FileToFetch:
    return FileToFetch(
        file_id=file_id,
        url=f"https://files.slack.com/files-pri/T1-{file_id}/chart.png",
        modality="image",
        format=file_format,
        name=name,
        editable=False,
    )


def test_every_file_is_kept_apart_under_its_workspace_and_ends_with_its_name():
    keys: set[str] = set()
    files = list(
        product(
            ("T1", "T2"),
            ("F1", "F2"),
            ("chart.png", "月次 レポート.png", "a/b.png", None),
        )
    )
    for team_id, file_id, name in files:
        key = file_key(team_id, _kept(name, file_id))

        assert key.startswith(f"{FILE_KEY_PREFIX}{team_id}/")
        # A file without a name is named by its ID.
        assert key.endswith("/" + (name or file_id))
        assert file_key(team_id, _kept("", file_id)) == file_key(
            team_id, _kept(None, file_id)
        )
        keys.add(key)
    assert len(keys) == len(files)


class _AwsError(Exception):
    def __init__(self, response: object) -> None:
        super().__init__("failed")
        self.response = response


def test_the_aws_error_code_is_read_wherever_there_is_one():
    # AccessDenied is what a key not kept answers without s3:ListBucket.
    for code, more in product(("NoSuchKey", "AccessDenied"), ({}, {"Message": "x"})):
        error = _AwsError({"Error": {"Code": code, **more}, "ResponseMetadata": {}})
        assert s3_error_code(error) == code
    # A connection failure, and answers that name no error.
    odd: list[object] = [None, "x", {}, {"Error": None}, {"Error": "x"}, {"Error": {}}]
    for error in (TimeoutError(), *map(_AwsError, odd)):
        assert s3_error_code(error) is None


def test_only_s3_saying_so_tells_that_no_copy_is_kept():
    assert is_not_kept(_AwsError({"Error": {"Code": "NoSuchKey"}}))
    for error in (
        # What S3 answers for a missing key without s3:ListBucket.
        _AwsError({"Error": {"Code": "AccessDenied"}}),
        _AwsError({"Error": {"Code": "NoSuchBucket"}}),
        _AwsError({}),
        _AwsError({"Error": "NoSuchKey"}),
        _AwsError("NoSuchKey"),
        TimeoutError(),
    ):
        assert not is_not_kept(error)


def test_only_a_file_that_stays_the_same_is_kept():
    file = _kept()
    for cache in ("the cache", None):
        assert cache_for(file, cache) == cache
        assert cache_for(replace(file, editable=True), cache) is None


def test_a_copy_is_served_as_a_type_of_its_format():
    for name, (_, mime_types) in CONVERSE_FORMATS.items():
        assert file_content_type(_kept(file_format=name)) in mime_types
    for name in ("", "PNG", "xyz"):
        assert file_content_type(_kept(file_format=name)) == "application/octet-stream"
