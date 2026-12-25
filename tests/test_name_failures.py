"""What looking up a thread's names leaves when a lookup fails.

`DisplayNames.fetch` looks up three people. Each run fails one of the
lookups, at every position and in every way Slack can fail it. Whatever
fails, the lookup raises nothing and gives the names that were found. What
it remembers decides the next turn: an ID that names nobody is not asked
again, a passing failure is, and without the users:read scope nothing is
asked any more, in this lookup or later.
"""

from __future__ import annotations

import asyncio

import aiohttp
from footfault import Boundary, Case, cases, check, only_when, raises, restores
from slack_sdk.web.async_client import AsyncWebClient
from slack_sdk.web.async_slack_response import AsyncSlackResponse
from test_reply_failures import response, slack_error

from cobito._names import DisplayNames

PEOPLE = {"U1": "alice", "U2": "bob", "U3": "carol"}

NO_SCOPE = raises(lambda: slack_error("missing_scope"))
NOBODY = raises(lambda: slack_error("user_not_found"))
PASSING = [
    raises(lambda: slack_error("ratelimited")),
    raises(lambda: aiohttp.ServerDisconnectedError()),
    raises(TimeoutError),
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

    def look_up() -> dict[str, str]:
        return asyncio.run(names.fetch(slack, list(PEOPLE)))

    boundary = Boundary(People, "users_info", failures=[NO_SCOPE, NOBODY, *PASSING])
    runs = cases(look_up, [boundary], before=restores(names))
    happy = next(runs)
    assert happy.result == PEOPLE

    def failed(case: Case[dict[str, str]]) -> str:
        assert case.failed_call is not None and case.failure is not None
        return str(case.failed_call.kwargs["user"])

    def asked(case: Case[dict[str, str]]) -> list[str]:
        return [str(call.kwargs["user"]) for call in case.calls]

    def the_lookup_gives_the_names_that_were_found(case: Case[dict[str, str]]):
        found = {uid: PEOPLE[uid] for uid in asked(case) if uid != failed(case)}
        assert case.result == found

    def without_the_scope_nothing_is_asked_any_more(case: Case[dict[str, str]]):
        only_when(case.failure is NO_SCOPE)
        assert asked(case)[-1] == failed(case)
        assert names.to_look_up(list(PEOPLE)) == []

    def any_other_failure_leaves_the_rest_asked(case: Case[dict[str, str]]):
        only_when(case.failure is not NO_SCOPE)
        assert asked(case) == list(PEOPLE)

    def an_id_that_names_nobody_is_not_asked_again(case: Case[dict[str, str]]):
        only_when(case.failure is NOBODY)
        assert names.to_look_up(list(PEOPLE)) == []

    def a_passing_failure_is_asked_again(case: Case[dict[str, str]]):
        only_when(case.failure is not NO_SCOPE and case.failure is not NOBODY)
        assert names.to_look_up(list(PEOPLE)) == [failed(case)]

    checked = check(
        runs,
        the_lookup_gives_the_names_that_were_found,
        without_the_scope_nothing_is_asked_any_more,
        any_other_failure_leaves_the_rest_asked,
        an_id_that_names_nobody_is_not_asked_again,
        a_passing_failure_is_asked_again,
    )
    assert checked == len(happy.calls) * 5
