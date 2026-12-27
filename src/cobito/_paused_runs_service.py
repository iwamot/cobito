"""Keeping paused runs that do not fit a Slack message's metadata in Amazon S3.

An app that keeps no state of its own carries what a stopped run needs to
go on in the metadata of the message that asks its question, and Slack keeps
little there. What does not fit goes to a bucket, through an S3 client the
caller makes (boto3's, say), and the metadata names the key. Nothing here
deletes a run; the bucket's lifecycle rule does, which is what removes the
runs nobody answers too.
"""

from __future__ import annotations

import asyncio
import json
from uuid import uuid4

from cobito._file_cache_service import S3Client

# The one prefix the runs are kept under, for permissions and lifecycle
# rules to name.
PAUSED_RUN_KEY_PREFIX = "paused-runs/"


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
        """
        key = f"{PAUSED_RUN_KEY_PREFIX}{uuid4()}.json"
        await asyncio.to_thread(
            self._s3.put_object,
            Bucket=self._bucket,
            Key=key,
            Body=json.dumps(run).encode("utf-8"),
            ContentType="application/json",
        )
        return key

    async def load(self, key: str) -> object:
        """
        Read back a paused run.

        Args:
            key (str): The key `store` gave.

        Returns:
            object: The run, as it was kept.
        """

        def get() -> bytes:
            return self._s3.get_object(Bucket=self._bucket, Key=key)["Body"].read()

        return json.loads(await asyncio.to_thread(get))
