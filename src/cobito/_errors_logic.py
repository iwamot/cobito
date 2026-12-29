"""Pure logic for reading why Slack refused a call."""

from __future__ import annotations

from slack_sdk.errors import SlackApiError
from slack_sdk.web.async_slack_response import AsyncSlackResponse


def error_reason(error: SlackApiError) -> str | None:
    """
    Give the reason Slack names for refusing a call.

    An answer need not come from Slack's API: a proxy or an outage page may
    answer in its place, with a body that is no JSON object and so names no
    reason.

    Args:
        error (SlackApiError): The error the call raised.

    Returns:
        str | None: The `error` of Slack's answer; None if the answer names
            none, or if there was no answer.
    """
    if not isinstance(error.response, AsyncSlackResponse):
        return None
    data = error.response.data
    reason = data.get("error") if isinstance(data, dict) else None
    return reason if isinstance(reason, str) else None
