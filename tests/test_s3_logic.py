from __future__ import annotations

from io import BytesIO

from cobito._s3_logic import NoContentError, body_in


def test_the_body_is_found_where_there_is_one_to_read():
    for content in (b"", b"abc"):
        body = BytesIO(content)
        assert body_in({"Body": body, "ContentLength": len(content)}) is body
    for odd in (None, "x", b"x", 1, [], {}):
        assert isinstance(body_in({"Body": odd}), NoContentError)
        assert isinstance(body_in(odd), NoContentError)
