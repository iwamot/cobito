"""What the copies of files in S3 give and leave when a call to S3 fails.

The bucket is the fake of `test_file_failures`. A copy that cannot be read
or kept costs only a download, so neither reading nor keeping ever raises.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable

import pytest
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

from cobito._file_cache_service import S3FileCache
from cobito._files_logic import file_key

COPIES = {file_key(TEAM, IMAGE): b"image", file_key(TEAM, DOCUMENT): b"document"}


def test_getting_a_copy_gives_it_or_none():
    s3 = FakeS3()
    s3.objects = dict(COPIES)
    runs = run(
        S3FileCache(s3, bucket=BUCKET, team_id=TEAM).get,
        args=[IMAGE],
        patches=[
            Patch(s3.get_object, failures=S3_FAILURES),
            # The connection can also be lost while the copy is read.
            Patch(Body.read, failures=[Failure(ConnectionError("cut off"))]),
        ],
    )
    assert next(runs).return_value == b"image"

    def a_copy_that_cannot_be_read_is_none(result: Result[bytes | None]) -> None:
        assert (result.raised, result.return_value) == (None, None)

    check(runs, a_copy_that_cannot_be_read_is_none)


def test_reading_a_copy_gives_it_or_raises():
    s3 = FakeS3()
    s3.objects = dict(COPIES)
    runs = run(
        S3FileCache(s3, bucket=BUCKET, team_id=TEAM)._read,
        args=[file_key(TEAM, DOCUMENT)],
        patches=[
            Patch(s3.get_object, failures=S3_FAILURES),
            Patch(Body.read, failures=[Failure(ConnectionError("cut off"))]),
        ],
    )
    assert next(runs).return_value == b"document"

    def a_copy_that_cannot_be_read_raises_why(result: Result[bytes]) -> None:
        assert [result.raised] == [f.effect for f in result.failures()]

    check(runs, a_copy_that_cannot_be_read_raises_why)


def test_keeping_a_copy_never_raises():
    s3 = FakeS3()
    runs = run(
        S3FileCache(s3, bucket=BUCKET, team_id=TEAM)._keep,
        args=[IMAGE, b"image"],
        patches=[Patch(s3.put_object, failures=S3_FAILURES)],
        reset=[s3],
    )
    next(runs)
    assert s3.objects == {file_key(TEAM, IMAGE): b"image"}

    def a_copy_s3_did_not_take_is_done_without(result: Result[None]) -> None:
        assert result.raised is None
        assert not s3.objects

    check(runs, a_copy_s3_did_not_take_is_done_without)


async def slowly[T](call: Callable[..., T], /, *args: object, **kwargs: object) -> T:
    """A call on a thread, which is over only after the loop has gone round."""
    for _ in range(5):
        await asyncio.sleep(0)
    return call(*args, **kwargs)


def test_settling_waits_until_each_copy_s3_takes_is_kept(
    monkeypatch: pytest.MonkeyPatch,
):
    # A real thread is waited for as the loop ends, settled or not.
    monkeypatch.setattr(asyncio, "to_thread", slowly)
    s3 = FakeS3()

    async def two_being_kept() -> list[S3FileCache]:
        cache = S3FileCache(s3, bucket=BUCKET, team_id=TEAM)
        cache.put(IMAGE, b"image")
        cache.put(DOCUMENT, b"document")
        return [cache]

    runs = run(
        S3FileCache.settle,
        args=two_being_kept,
        patches=[Patch(s3.put_object, failures=S3_FAILURES)],
        reset=[s3],
    )
    next(runs)
    assert s3.objects == COPIES

    def every_copy_but_a_refused_one_is_kept(result: Result[None]) -> None:
        refused = {call.kwargs["Key"] for call in result.failed_calls()}
        assert result.raised is None
        assert s3.objects == {
            key: content for key, content in COPIES.items() if key not in refused
        }

    check(runs, every_copy_but_a_refused_one_is_kept)
