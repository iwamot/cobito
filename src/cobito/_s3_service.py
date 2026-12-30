"""The Amazon S3 calls cobito makes, through a client the app makes (boto3's, say).

So the AWS SDK, the credentials, and the region are the app's. The client's
calls block, so each is made on a thread.
"""

from __future__ import annotations

import asyncio
from typing import Protocol, TypedDict

from cobito._s3_logic import NoContentError, ObjectBody, body_in


class GetObjectResponse(TypedDict):
    """The part of an S3 GetObject response cobito reads."""

    Body: ObjectBody


class S3Client(Protocol):
    """The S3 calls cobito makes, as a boto3 client has them.

    Each takes the AWS API's own keyword arguments (`Bucket`, `Key`, and so
    on).
    """

    def get_object(self, **kwargs: str) -> GetObjectResponse:
        """Read an object."""
        ...

    def put_object(self, **kwargs: str | bytes) -> object:
        """Write an object."""
        ...


async def read_object(s3: S3Client, *, bucket: str, key: str) -> bytes:
    """
    Read what an object holds.

    Args:
        s3 (S3Client): The client.
        bucket (str): The bucket.
        key (str): The object's key.

    Returns:
        bytes: The content.
    """
    return await asyncio.to_thread(_read, s3, bucket, key)


async def write_object(
    s3: S3Client, *, bucket: str, key: str, content: bytes, content_type: str
) -> None:
    """
    Write an object.

    Args:
        s3 (S3Client): The client.
        bucket (str): The bucket.
        key (str): The object's key.
        content (bytes): What it is to hold.
        content_type (str): The media type it is served as.
    """
    await asyncio.to_thread(
        s3.put_object, Bucket=bucket, Key=key, Body=content, ContentType=content_type
    )


def _read(s3: S3Client, bucket: str, key: str) -> bytes:
    """Read an object to its end, which is a second call to S3."""
    body = body_in(s3.get_object(Bucket=bucket, Key=key))
    if isinstance(body, NoContentError):
        raise body
    return body.read()
