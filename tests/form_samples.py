"""What the tests of forms have in common."""

from __future__ import annotations

import html
import re
from dataclasses import replace

from cobito._form_schema_logic import FieldKind, FormField

# Limits, low and high.
LIMITS = [(low, high) for low in (None, 0, 1, 3) for high in (None, 1, 3, 9)]

# Text that mrkdwn would read as something else than what was typed, and text
# it would not.
MARKUP = [
    "R&D",
    "a < b > c",
    "<!channel>",
    "<@U123>",
    "<https://a.example|b>",
    "&amp;",
    "&lt;!here&gt;",
    'it\'s "10%"',
    "表",
]


def field_of(kind: FieldKind, **given: object) -> FormField:
    base = FormField(name="f", title="Field", kind=kind, required=False)
    return replace(base, **given)


def as_slack_shows(mrkdwn: str) -> str:
    """What Slack shows of mrkdwn that is to hold no markup of its own."""
    assert not re.search("[<>]", mrkdwn), mrkdwn
    assert not re.search("&(?!(amp|lt|gt);)", mrkdwn), mrkdwn
    return html.unescape(mrkdwn)
