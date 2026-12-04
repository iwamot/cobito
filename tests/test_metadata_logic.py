from __future__ import annotations

import pytest

from cobito import metadata_bytes


@pytest.mark.parametrize(
    ("metadata", "size"),
    [
        ({}, 2),
        ({"a": 1}, len('{"a":1}')),
        ({"a": [1, 2]}, len('{"a":[1,2]}')),
        # Slack escapes "/" as "\/".
        ({"u": "a/b/c"}, len('{"u":"a\\/b\\/c"}')),
        # And counts the rest as ASCII JSON.
        ({"t": "あ"}, len('{"t":"\\u3042"}')),
        ({"t": 'q"\n'}, len('{"t":"q\\"\\n"}')),
    ],
)
def test_metadata_is_counted_as_slack_escapes_it(metadata, size):
    assert metadata_bytes(metadata) == size
