"""What looking up a thread's names leaves when a lookup fails.

`DisplayNames.fetch` looks up three people. Each run fails one of the
lookups, at every position and in every way Slack can fail it, or all of
them. Whatever fails, the lookup raises nothing and gives the names that
were found. What it remembers decides the next turn: an ID that names
nobody is not asked again, a passing failure is, and without the
users:read scope nothing is asked any more, in this lookup or later.
"""

from __future__ import annotations

import aiohttp
from footfault import Failure, Patch, Result, check, run
from slack_sdk.errors import SlackApiError
from slack_sdk.web.async_client import AsyncWebClient
from slack_sdk.web.async_slack_response import AsyncSlackResponse
from test_reply_failures import response, slack_error

from cobito._names_service import DisplayNames

PEOPLE = {"U1": "alice", "U2": "bob", "U3": "carol"}

NO_SCOPE = Failure(slack_error("missing_scope"))
NOBODY = Failure(slack_error("user_not_found"))
# What a proxy in between may answer: slack_sdk keeps a text/plain body as it is.
NOT_JSON = SlackApiError("The request to the Slack API failed.", response({}))
NOT_JSON.response.data = "Bad gateway"
PASSING = [
    Failure(NOT_JSON),
    Failure(slack_error("ratelimited")),
    Failure(aiohttp.ServerDisconnectedError()),
    Failure(TimeoutError),
]


class People(AsyncWebClient):
    async def users_info(self, **kwargs: object) -> AsyncSlackResponse:
        user_id = kwargs["user"]
        assert isinstance(user_id, str)
        profile = {"display_name": PEOPLE[user_id]}
        return response({"ok": True, "user": {"id": user_id, "profile": profile}})


def test_a_failed_lookup_gives_the_names_found_and_remembers_only_what_lasts():
    slack = People()
    names = DisplayNames()

    lookup = Patch(slack.users_info, failures=[NO_SCOPE, NOBODY, *PASSING])
    runs = run(names.fetch, [lookup], args=[slack, list(PEOPLE)], reset=[names])
    happy = next(runs)
    assert happy.return_value == PEOPLE

    def failed(result: Result[dict[str, str]]) -> list[str]:
        return [str(call.kwargs["user"]) for call in result.failed_calls()]

    def asked(result: Result[dict[str, str]]) -> list[str]:
        return [str(call.kwargs["user"]) for call in result.calls()]

    def the_lookup_gives_the_names_that_were_found(result: Result[dict[str, str]]):
        found = {uid: PEOPLE[uid] for uid in asked(result) if uid not in failed(result)}
        assert result.return_value == found

    def without_the_scope_nothing_is_asked_any_more(result: Result[dict[str, str]]):
        if NO_SCOPE in result.failures():
            assert asked(result)[-1:] == failed(result)
            assert names.to_look_up(list(PEOPLE)) == []

    def any_other_failure_leaves_the_rest_asked(result: Result[dict[str, str]]):
        if NO_SCOPE not in result.failures():
            assert asked(result) == list(PEOPLE)

    def an_id_that_names_nobody_is_not_asked_again(result: Result[dict[str, str]]):
        if NOBODY in result.failures():
            assert names.to_look_up(list(PEOPLE)) == []

    def a_passing_failure_is_asked_again(result: Result[dict[str, str]]):
        if NO_SCOPE not in result.failures() and NOBODY not in result.failures():
            assert names.to_look_up(list(PEOPLE)) == failed(result)

    checked = check(
        runs,
        the_lookup_gives_the_names_that_were_found,
        without_the_scope_nothing_is_asked_any_more,
        any_other_failure_leaves_the_rest_asked,
        an_id_that_names_nobody_is_not_asked_again,
        a_passing_failure_is_asked_again,
    )
    # Each lookup in each way, and all of them at once.
    assert checked == len(happy.calls()) * 6 + 1
