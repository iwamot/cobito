from __future__ import annotations

from collections.abc import Mapping

from slack_sdk.errors import SlackApiError
from slack_sdk.web.async_client import AsyncWebClient
from slack_sdk.web.async_slack_response import AsyncSlackResponse

from cobito._errors_logic import error_reason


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
