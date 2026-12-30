from __future__ import annotations

from collections.abc import Mapping

import aiohttp
import pytest
from aiohttp.client_reqrep import ConnectionKey
from slack_sdk.errors import SlackApiError, SlackRequestError
from slack_sdk.web.async_client import AsyncWebClient
from slack_sdk.web.async_slack_response import AsyncSlackResponse

from cobito._errors_logic import error_reason, may_have_gone_through

# Where a connection was to be made to.
KEY = ConnectionKey("slack.com", 443, True, True, None, None, None)


def _error(data: Mapping[str, object] | str | None) -> SlackApiError:
    # What slack_sdk makes of an answer: a JSON body is a dict, and a
    # text/plain one a str.
    response = AsyncSlackResponse(
        client=AsyncWebClient(),
        http_verb="POST",
        api_url="https://slack.com/api/users.info",
        req_args={},
        data={},
        headers={},
        status_code=503,
    )
    response.data = data
    return SlackApiError("msg_too_long", response)


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (_error({"ok": False, "error": "msg_too_long"}), "msg_too_long"),
        (_error({"ok": False, "error": "user_not_found"}), "user_not_found"),
        (_error({"ok": False, "error": ""}), ""),
        # The answer names no reason.
        (_error({"ok": False}), None),
        (_error({"ok": False, "error": None}), None),
        (_error({"ok": False, "error": 42}), None),
        (_error({}), None),
        # A page that came in place of Slack's answer.
        (_error("msg_too_long"), None),
        (_error("error"), None),
        (_error(""), None),
        (_error(None), None),
        # slack_sdk attaches aiohttp's own response when the body was not JSON.
        (SlackApiError("msg_too_long", object()), None),
        (SlackApiError("msg_too_long", None), None),
        (SlackApiError("msg_too_long", {"error": "msg_too_long"}), None),
        (SlackApiError("msg_too_long", "msg_too_long"), None),
        # There was no answer.
        (TimeoutError("msg_too_long"), None),
        (SlackRequestError("msg_too_long"), None),
    ],
)
def test_error_reason(error: Exception, expected: str | None):
    assert error_reason(error) == expected


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        # Slack refused it.
        (_error({"ok": False, "error": "msg_too_long"}), False),
        (_error({"ok": False, "error": "message_not_in_streaming_state"}), False),
        (_error({"ok": False, "error": "missing_scope"}), False),
        (_error({"ok": False, "error": "ratelimited"}), False),
        (_error({"ok": False, "error": "request_timeout"}), False),
        (_error({"ok": False, "error": "service_unavailable"}), False),
        # Slack documents of these that some aspect of the operation may have
        # succeeded before the error.
        (_error({"ok": False, "error": "internal_error"}), True),
        (_error({"ok": False, "error": "fatal_error"}), True),
        # Nothing is sent without a connection.
        (aiohttp.ClientConnectorError(KEY, OSError("refused")), False),
        (aiohttp.ConnectionTimeoutError(), False),
        # The SDK's own refusal of a call, which it does not send.
        (SlackRequestError("Cannot append to stream"), False),
        # A page that came in place of Slack's answer: HTML, plain text, no body.
        (_error({}), True),
        (_error("Bad gateway"), True),
        (_error(""), True),
        (_error(None), True),
        # One said to be JSON that is not, with aiohttp's own response.
        (SlackApiError("Unexpected body", object()), True),
        # What the SDK raises for a plain-text page with status 200, whose text
        # it takes for a JSON object.
        (AttributeError("'str' object has no attribute 'get'"), True),
        # The answer never came.
        (aiohttp.ServerDisconnectedError(), True),
        (aiohttp.ClientPayloadError("cut off"), True),
        (aiohttp.ServerTimeoutError(), True),
        (TimeoutError(), True),
    ],
)
def test_may_have_gone_through(error: Exception, expected: bool):
    assert may_have_gone_through(error) is expected
