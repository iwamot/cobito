from __future__ import annotations

from dataclasses import replace
from itertools import product

from slack_sdk.errors import SlackApiError
from test_errors_logic import _error

from cobito._names_logic import (
    KnownNames,
    is_worth_looking_up,
    names_of,
    with_failure,
    with_user,
)

IDS = ["U1", "U2", "U3"]
KINDS = list(product(("named", "unnamed", "unknown"), repeat=len(IDS)))


def _known(kinds: tuple[str, ...], *, readable: bool = True) -> KnownNames:
    """What is known when each of the IDs is of its kind."""
    of = dict(zip(IDS, kinds, strict=True))
    return KnownNames(
        names={uid: f"Name of {uid}" for uid in IDS if of[uid] == "named"},
        unnamed=frozenset(uid for uid in IDS if of[uid] == "unnamed"),
        readable=readable,
    )


KNOWN = [
    _known(kinds, readable=readable) for kinds in KINDS for readable in (False, True)
]


def test_the_names_of_those_that_have_one_are_given():
    for kinds in KINDS:
        for count in range(len(IDS) + 1):
            named = [i for i in range(count) if kinds[i] == "named"]
            assert names_of(_known(kinds), [*IDS[:count], "U9"]) == {
                IDS[i]: f"Name of {IDS[i]}" for i in named
            }


def test_only_an_id_nothing_is_known_of_is_looked_up_while_the_bot_may():
    for kinds in KINDS:
        for uid, kind in zip(IDS, kinds, strict=True):
            assert is_worth_looking_up(_known(kinds), uid) == (kind == "unknown")
            assert not is_worth_looking_up(_known(kinds, readable=False), uid)


def test_a_user_found_is_remembered_with_a_name_or_as_without_one():
    for known in KNOWN:
        named = with_user(known, "U1", {"profile": {"display_name": "Ann"}})
        assert named == replace(known, names={**known.names, "U1": "Ann"})
        # Somebody with no name filled in, and what is no user.
        nameless: tuple[object, ...] = ({"profile": {}}, {"name": 42}, {}, None, "Ann")
        for user in nameless:
            unnamed = with_user(known, "U1", user)
            assert unnamed == replace(known, unnamed=known.unnamed | {"U1"})


def test_only_a_failure_that_lasts_is_remembered():
    passing = [
        _error({"ok": False, "error": "ratelimited"}),
        _error({}),
        SlackApiError("no answer", None),
        TimeoutError(),
    ]
    for known in KNOWN:
        for error in passing:
            assert with_failure(known, "U1", error) == known
        nobody = _error({"ok": False, "error": "user_not_found"})
        assert with_failure(known, "U1", nobody) == replace(
            known, unnamed=known.unnamed | {"U1"}
        )
        # The names found before stay.
        no_scope = _error({"ok": False, "error": "missing_scope"})
        assert with_failure(known, "U1", no_scope) == replace(known, readable=False)
