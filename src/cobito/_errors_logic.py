"""Pure logic for reading what a failed call to Slack tells."""

from __future__ import annotations

import aiohttp
from slack_sdk.errors import SlackApiError
from slack_sdk.web.async_slack_response import AsyncSlackResponse

# Slack's own errors that, as its documentation says, may come after some
# aspect of the operation succeeded.
_UNSURE_REASONS = frozenset({"internal_error", "fatal_error"})


def error_reason(error: Exception) -> str | None:
    """
    Give the reason Slack names for refusing a call.

    An answer need not come from Slack's API: a proxy or an outage page may
    answer in its place, with a body that is no JSON object and so names no
    reason.

    Args:
        error (Exception): What the call raised.

    Returns:
        str | None: The `error` of Slack's answer; None if the answer names
            none, or if there was no answer.
    """
    if not isinstance(error, SlackApiError) or not isinstance(
        error.response, AsyncSlackResponse
    ):
        return None
    data = error.response.data
    reason = data.get("error") if isinstance(data, dict) else None
    return reason if isinstance(reason, str) else None


def may_have_gone_through(error: Exception) -> bool:
    """
    Tell whether a call that failed may have done what it was to do.

    It may when Slack's answer never came: the connection was lost, the call
    timed out, or something in between answered in Slack's place. It may as
    well when Slack answers that it failed on the way.

    Args:
        error (Exception): What the SDK's call raised.

    Returns:
        bool: True when the call may have gone through or not, False when Slack
            refused it, or it was never sent.
    """
    if isinstance(error, aiohttp.ClientConnectorError | aiohttp.ConnectionTimeoutError):
        return False
    if isinstance(error, SlackApiError):
        reason = error_reason(error)
        return reason is None or reason in _UNSURE_REASONS
    # The SDK raises AttributeError when a plain-text page comes with status
    # 200: it reads the page's text as if it were a JSON object.
    return isinstance(error, aiohttp.ClientError | TimeoutError | AttributeError)
