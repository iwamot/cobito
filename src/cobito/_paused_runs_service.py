"""Keeping paused runs that do not fit a Slack message's metadata in Amazon S3.

An app that keeps no state of its own carries what a stopped run needs to
go on in the metadata of the message that asks its question, and Slack keeps
little there. What does not fit goes to a bucket, through an S3 client the
caller makes (boto3's, say), and the metadata names the key. Nothing here
deletes a run; the bucket's lifecycle rule does, which is what removes the
runs nobody answers too.
"""

from __future__ import annotations

from uuid import uuid4

from cobito._paused_runs_logic import (
    NotAPausedRunError,
    paused_run_content,
    paused_run_key,
    read_paused_run,
)
from cobito._s3_service import S3Client, read_object, write_object


class S3PausedRuns:
    """Paused runs kept as JSON in an S3 bucket."""

    def __init__(self, s3: S3Client, *, bucket: str) -> None:
        """
        Keep paused runs in a bucket.

        Args:
            s3 (S3Client): An S3 client, such as boto3's.
            bucket (str): The bucket.
        """
        self._s3 = s3
        self._bucket = bucket

    async def store(self, run: object) -> str:
        """
        Keep a paused run.

        Args:
            run (object): The run, any JSON value.

        Returns:
            str: The key it is kept under.

        Raises:
            ValueError: If the run is no JSON value.
        """
        content = paused_run_content(run)
        if isinstance(content, NotAPausedRunError):
            raise content
        key = paused_run_key(str(uuid4()))
        await write_object(
            self._s3,
            bucket=self._bucket,
            key=key,
            content=content,
            content_type="application/json",
        )
        return key

    async def load(self, key: str) -> object:
        """
        Read back a paused run.

        Args:
            key (str): The key `store` gave.

        Returns:
            object: The run, as it was kept.

        Raises:
            ValueError: If what is kept there cannot be read as a run.
        """
        run = read_paused_run(await read_object(self._s3, bucket=self._bucket, key=key))
        if isinstance(run, NotAPausedRunError):
            raise run
        return run
