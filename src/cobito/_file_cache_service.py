"""Keeping copies of Slack files in Amazon S3, so a file is downloaded once.

Slack holds the files and the bucket holds copies, so a copy that cannot be
read or kept costs only a download: no S3 failure fails or delays a reply.
Each is logged, and the file comes from Slack instead. Nothing here deletes a
copy; the bucket's lifecycle rule does.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from cobito._file_cache_logic import file_content_type, file_key, is_not_kept
from cobito._files_logic import FileToFetch
from cobito._s3_service import S3Client, read_object, write_object

logger = logging.getLogger(__name__)


class S3FileCache:
    """Copies of one workspace's Slack files in an S3 bucket, for `fetch_files`.

    Open one with `s3_file_cache`, which sees through what `put` starts.
    """

    def __init__(self, s3: S3Client, *, bucket: str, team_id: str) -> None:
        self._s3 = s3
        self._bucket = bucket
        self._team_id = team_id
        self._keeping: list[asyncio.Task[None]] = []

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
            content = await read_object(self._s3, bucket=self._bucket, key=key)
        except Exception as error:
            if not is_not_kept(error):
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
        self._keeping.append(asyncio.create_task(self._keep(selection, content)))

    async def _keep(self, selection: FileToFetch, content: bytes) -> None:
        """Keep a copy of a file; a failure leaves it to be downloaded again."""
        key = file_key(self._team_id, selection)
        try:
            await write_object(
                self._s3,
                bucket=self._bucket,
                key=key,
                content=content,
                content_type=file_content_type(selection),
            )
        except Exception:
            logger.exception("Failed to keep a file (key: %s)", key)
            return
        logger.debug("Kept a file (key: %s)", key)

    async def _see_through(self) -> None:
        """Wait for the copies being kept."""
        await asyncio.gather(*self._keeping)


@asynccontextmanager
async def s3_file_cache(
    s3: S3Client, *, bucket: str, team_id: str
) -> AsyncGenerator[S3FileCache]:
    """
    Open the copies of a workspace's files, for one reply.

    A copy is kept without holding up the reply. Leaving the block waits for
    those not kept yet: a process that stops after the reply, as AWS Lambda
    freezes one, would cut them short.

    Args:
        s3 (S3Client): An S3 client, such as boto3's.
        bucket (str): The bucket.
        team_id (str): The workspace.

    Yields:
        S3FileCache: The copies, to hand to `fetch_files`.
    """
    cache = S3FileCache(s3, bucket=bucket, team_id=team_id)
    try:
        yield cache
    finally:
        await cache._see_through()
