"""What the copies of files in S3 give and leave when a call to S3 fails.

The bucket is the fake of `test_file_failures`. A copy that cannot be read
or kept costs only a download, so neither reading nor keeping ever raises.
"""

from __future__ import annotations

from footfault import Failure, Patch, Result, check, run
from test_file_failures import (
    BUCKET,
    DOCUMENT,
    IMAGE,
    S3_FAILURES,
    TEAM,
    Body,
    FakeS3,
)

from cobito._file_cache import S3FileCache
from cobito._files_logic import file_key

COPIES = {file_key(TEAM, IMAGE): b"image", file_key(TEAM, DOCUMENT): b"document"}


def test_getting_a_copy_gives_it_or_none():
    s3 = FakeS3()
    s3.objects = dict(COPIES)

    async def get() -> bytes | None:
        return await S3FileCache(s3, bucket=BUCKET, team_id=TEAM).get(IMAGE)

    runs = run(
        get,
        [
            Patch(s3.get_object, failures=S3_FAILURES),
            # The connection can also be lost while the copy is read.
            Patch(Body.read, failures=[Failure(ConnectionError("cut off"))]),
        ],
    )
    assert next(runs).return_value == b"image"

    def a_copy_that_cannot_be_read_is_none(result: Result[bytes | None]) -> None:
        assert result.return_value is None

    check(runs, a_copy_that_cannot_be_read_is_none)


def test_settling_waits_until_each_copy_s3_takes_is_kept():
    s3 = FakeS3()

    async def settle() -> dict[str, bytes]:
        cache = S3FileCache(s3, bucket=BUCKET, team_id=TEAM)
        cache.put(IMAGE, b"image")
        cache.put(DOCUMENT, b"document")
        await cache.settle()
        # Read while the loop still runs: once it ends, it waits for the
        # threads the copies are kept on.
        return dict(s3.objects)

    runs = run(settle, [Patch(s3.put_object, failures=S3_FAILURES)], reset=[s3])
    assert next(runs).return_value == COPIES

    def every_copy_but_a_refused_one_is_kept(
        result: Result[dict[str, bytes]],
    ) -> None:
        refused = {call.kwargs["Key"] for call in result.failed_calls()}
        assert result.return_value == {
            key: content for key, content in COPIES.items() if key not in refused
        }

    check(runs, every_copy_but_a_refused_one_is_kept)
