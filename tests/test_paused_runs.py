"""A paused run is read back from the bucket as it was kept."""

from __future__ import annotations

import asyncio

from test_file_failures import FakeS3

from cobito._paused_runs import PAUSED_RUN_KEY_PREFIX, S3PausedRuns


def test_each_run_is_read_back_as_it_was_kept():
    s3 = FakeS3()
    paused = S3PausedRuns(s3, bucket="bucket")
    runs: list[object] = [
        {"messages": [{"role": "user", "content": "日本語 \ud83d"}], "n": 1.5},
        [],
        None,
        {"messages": []},
        {"messages": []},
    ]

    keys = [asyncio.run(paused.store(run)) for run in runs]

    assert [asyncio.run(paused.load(key)) for key in keys] == runs
    assert len(set(keys)) == len(runs)
    assert all(key.startswith(PAUSED_RUN_KEY_PREFIX) for key in keys)
