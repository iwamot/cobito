"""Keeping copies of Slack files in Amazon S3, so a file is downloaded once.

The bucket is read through a client the caller makes (boto3's, say), so
cobito leaves the AWS SDK, the credentials, and the region to the app. Slack
holds the files and the bucket holds copies, so a copy that cannot be read or
kept costs only a download: no S3 failure fails or delays a reply. Each is
logged, and the file comes from Slack instead. Nothing here deletes a copy;
the bucket's lifecycle rule does.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Protocol, TypedDict

from cobito._files_logic import (
    FileToFetch,
    file_content_type,
    file_key,
    s3_error_code,
)

logger = logging.getLogger(__name__)


class _Body(Protocol):
    def read(self) -> bytes: ...


class GetObjectResponse(TypedDict):
    """The part of an S3 GetObject response the cache reads."""

    Body: _Body


class S3Client(Protocol):
    """The S3 calls the cache makes, as a boto3 client has them.

    Each takes the AWS API's own keyword arguments (`Bucket`, `Key`, and so
    on).
    """

    def get_object(self, **kwargs: str) -> GetObjectResponse:
        """Read an object."""
        ...

    def put_object(self, **kwargs: str | bytes) -> object:
        """Write an object."""
        ...


class S3FileCache:
    """
    Copies of one workspace's Slack files in an S3 bucket, for `fetch_files`.

    Make one for each reply, and call `settle` when the reply is done: `put`
    keeps a copy without holding up the reply, and a process that stops
    after the reply, as AWS Lambda freezes one, would cut it short.
    """

    def __init__(self, s3: S3Client, *, bucket: str, team_id: str) -> None:
        """
        Use a bucket for a workspace's files.

        Args:
            s3 (S3Client): An S3 client, such as boto3's.
            bucket (str): The bucket.
            team_id (str): The workspace.
        """
        self._s3 = s3
        self._bucket = bucket
        self._team_id = team_id
        self._keeping: set[asyncio.Task[None]] = set()

    async def get(self, selection: FileToFetch) -> bytes | None:
        """
        Return the kept copy of a file.

        Args:
            selection (FileToFetch): The file.

        Returns:
            bytes | None: The copy, or None when there is none or it cannot
                be read.
        """
        key = file_key(self._team_id, selection)
        try:
            content = await asyncio.to_thread(self._read, key)
        except Exception as error:
            # Without s3:ListBucket, S3 answers a missing key with
            # AccessDenied rather than NoSuchKey, which is logged here.
            if s3_error_code(error) == "NoSuchKey":
                return None
            logger.exception("Failed to read a kept file (key: %s)", key)
            return None
        logger.debug("Read a kept file (key: %s)", key)
        return content

    def put(self, selection: FileToFetch, content: bytes) -> None:
        """
        Start keeping a copy of a file, without waiting for it.

        Args:
            selection (FileToFetch): The file.
            content (bytes): The file's content.
        """
        self._keeping.add(asyncio.create_task(self._keep(selection, content)))

    async def settle(self) -> None:
        """Wait for the copies being kept."""
        await asyncio.gather(*self._keeping)
        self._keeping.clear()

    def _read(self, key: str) -> bytes:
        return self._s3.get_object(Bucket=self._bucket, Key=key)["Body"].read()

    async def _keep(self, selection: FileToFetch, content: bytes) -> None:
        key = file_key(self._team_id, selection)
        try:
            await asyncio.to_thread(
                self._s3.put_object,
                Bucket=self._bucket,
                Key=key,
                Body=content,
                ContentType=file_content_type(selection),
            )
        except Exception:
            logger.exception("Failed to keep a file (key: %s)", key)
            return
        logger.debug("Kept a file (key: %s)", key)
