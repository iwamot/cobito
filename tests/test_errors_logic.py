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


def test_a_reason_is_what_slack_answered_if_it_answered():
    for reason in ("msg_too_long", "user_not_found", ""):
        assert error_reason(_error({"ok": False, "error": reason})) == reason
    for data in (
        {"ok": False},
        {"ok": False, "error": None},
        {"ok": False, "error": 42},
        {},
        "msg_too_long",
        "error",
        "",
        None,
    ):
        assert error_reason(_error(data)) is None


def test_an_error_without_an_answer_of_slack_has_no_reason():
    # slack_sdk attaches aiohttp's own response when the body was not JSON.
    for response in (None, object(), {"error": "msg_too_long"}, "msg_too_long"):
        assert error_reason(SlackApiError("msg_too_long", response)) is None
    for error in (TimeoutError("msg_too_long"), SlackRequestError("msg_too_long")):
        assert error_reason(error) is None


def test_only_what_slack_refused_is_sure_not_to_have_gone_through():
    refusals = [
        "msg_too_long",
        "message_not_in_streaming_state",
        "missing_scope",
        "ratelimited",
        "request_timeout",
        "service_unavailable",
    ]
    for reason in refusals:
        error = _error({"ok": False, "error": reason})
        assert not may_have_gone_through(error), reason
    # Nothing is sent without a connection.
    unconnected = aiohttp.ClientConnectorError(KEY, OSError("refused"))
    for error in (unconnected, aiohttp.ConnectionTimeoutError()):
        assert not may_have_gone_through(error), error
    # The SDK's own refusal of a call, which it does not send.
    assert not may_have_gone_through(SlackRequestError("Cannot append to stream"))

    # Slack documents of these that some aspect of the operation may have
    # succeeded before the error.
    for reason in ("internal_error", "fatal_error"):
        assert may_have_gone_through(_error({"ok": False, "error": reason})), reason
    # A page that came in place of Slack's answer: HTML, plain text, no body.
    for data in ({}, "Bad gateway", "", None):
        assert may_have_gone_through(_error(data)), data
    # One said to be JSON that is not, with aiohttp's own response.
    assert may_have_gone_through(SlackApiError("Unexpected body", object()))
    for error in (
        aiohttp.ServerDisconnectedError(),
        aiohttp.ClientPayloadError("cut off"),
        aiohttp.ServerTimeoutError(),
        TimeoutError(),
    ):
        assert may_have_gone_through(error), error


def test_a_plain_text_page_with_status_200_may_have_gone_through():
    answer = _error("upstream busy").response
    answer.status_code = 200
    # The SDK takes the page's text for a JSON object.
    with pytest.raises(AttributeError) as raised:
        answer.validate()
    assert may_have_gone_through(raised.value)
