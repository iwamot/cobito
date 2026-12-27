"""A paused run that cannot be kept or read back is an error, not a wrong run."""

from __future__ import annotations

from footfault import Failure, Patch, Result, check, run
from test_file_failures import BUCKET, S3_FAILURES, Body, FakeS3, S3Error

from cobito import S3PausedRuns

PAUSED = {"messages": [{"role": "user", "content": "続けて"}], "step": 3}


def test_storing_a_run_gives_a_key_only_when_it_was_kept():
    s3 = FakeS3()

    async def store() -> str | Exception:
        try:
            return await S3PausedRuns(s3, bucket=BUCKET).store(PAUSED)
        except (S3Error, ConnectionError) as error:
            return error

    runs = run(store, [Patch(s3.put_object, failures=S3_FAILURES)], reset=[s3])
    happy = next(runs)
    assert list(s3.objects) == [happy.return_value]

    def a_run_not_kept_raises_why(result: Result[str | Exception]) -> None:
        assert [result.return_value] == [f.effect for f in result.failures()]
        assert not s3.objects

    check(runs, a_run_not_kept_raises_why)


def test_loading_a_run_gives_it_as_it_was_kept_or_raises():
    s3 = FakeS3()

    async def load() -> object:
        paused_runs = S3PausedRuns(s3, bucket=BUCKET)
        key = await paused_runs.store(PAUSED)
        try:
            return await paused_runs.load(key)
        except (S3Error, ConnectionError) as error:
            return error

    runs = run(
        load,
        [
            Patch(s3.get_object, failures=S3_FAILURES),
            Patch(Body.read, failures=[Failure(ConnectionError("cut off"))]),
        ],
        reset=[s3],
    )
    assert next(runs).return_value == PAUSED

    def a_run_not_read_raises_why(result: Result[object]) -> None:
        assert [result.return_value] == [f.effect for f in result.failures()]

    check(runs, a_run_not_read_raises_why)
