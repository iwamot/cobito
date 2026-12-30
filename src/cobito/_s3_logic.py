"""Pure logic for reading what Amazon S3 answered."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Protocol, runtime_checkable


@runtime_checkable
class ObjectBody(Protocol):
    """What an object's content is read from."""

    def read(self) -> bytes:
        """Read it to its end."""
        ...


class NoContentError(ValueError):
    """S3 answered without an object's content."""


def body_in(answer: object) -> ObjectBody | NoContentError:
    """
    Find what an object's content is read from.

    Args:
        answer (object): What S3 answered to GetObject.

    Returns:
        ObjectBody | NoContentError: It; or, returned rather than raised, that
            the answer has none.
    """
    body = answer.get("Body") if isinstance(answer, Mapping) else None
    if not isinstance(body, ObjectBody):
        return NoContentError("S3's answer holds no `Body` to read.")
    return body
