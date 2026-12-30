"""Pure logic for the copies of Slack files kept in Amazon S3."""

from __future__ import annotations

from cobito._fields_logic import fields_in
from cobito._files_logic import CONVERSE_FORMATS, FileToFetch

# The one prefix an `S3FileCache` keeps files under, for its permissions to
# name. It says where the files come from, so it can sit beside an app's own
# prefixes in a shared bucket.
FILE_KEY_PREFIX = "slack-files/"


def file_key(team_id: str, selection: FileToFetch) -> str:
    """
    Name the object a Slack file is kept as.

    The key starts with the workspace, so permissions can be narrowed to
    one, and ends with the file's name, so whoever is later handed the
    object can tell its type from it; the file ID keeps two files of the
    same name apart.

    Args:
        team_id (str): The workspace the file belongs to.
        selection (FileToFetch): The file.

    Returns:
        str: The object's key.
    """
    name = selection.name or selection.file_id
    return f"{FILE_KEY_PREFIX}{team_id}/{selection.file_id}/{name}"


def file_content_type(selection: FileToFetch) -> str:
    """
    Name the media type a kept file is served as.

    Args:
        selection (FileToFetch): The file.

    Returns:
        str: The file's MIME type; the one of plain bytes for a format that is
            not in `CONVERSE_FORMATS`.
    """
    _, mime_types = CONVERSE_FORMATS.get(
        selection.format, (None, ("application/octet-stream",))
    )
    return mime_types[0]


def s3_error_code(error: BaseException) -> object:
    """
    Read the AWS error code an S3 call failed with.

    A boto3 client raises botocore's ClientError, which carries the code in
    its `response`; this reads it there, so cobito needs no botocore.

    Args:
        error (BaseException): What the call raised.

    Returns:
        object: The code, such as "NoSuchKey", or None for an error that
            carries none.
    """
    response = getattr(error, "response", None)
    if not isinstance(response, dict):
        return None
    return fields_in(response, "Error").get("Code")


def is_not_kept(error: BaseException) -> bool:
    """
    Tell whether reading a copy failed because there is none.

    Without s3:ListBucket, S3 answers a missing key with AccessDenied rather
    than NoSuchKey, which does not tell.

    Args:
        error (BaseException): What the S3 call raised.

    Returns:
        bool: True when S3 says that there is no such key.
    """
    return s3_error_code(error) == "NoSuchKey"


def cache_for[C](selection: FileToFetch, cache: C | None) -> C | None:
    """
    Say where a file's copy is looked for and kept.

    Args:
        selection (FileToFetch): The file.
        cache (C | None): Where copies are kept, if anywhere.

    Returns:
        C | None: The cache, or None for a file whose content can change under
            the same ID, which a copy would hide.
    """
    return None if selection.editable else cache
