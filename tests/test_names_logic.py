from __future__ import annotations

import pytest
from slack_sdk.errors import SlackApiError
from test_errors_logic import _error

from cobito._names_logic import (
    KnownNames,
    is_worth_looking_up,
    names_of,
    with_failure,
    with_user,
)

NOTHING = KnownNames()
# U1 has a name and U2 has none.
KNOWN = KnownNames(names={"U1": "Ann"}, unnamed=frozenset({"U2"}))
UNREADABLE = KnownNames(names={"U1": "Ann"}, unnamed=frozenset({"U2"}), readable=False)


@pytest.mark.parametrize(
    ("known", "user_ids", "expected"),
    [
        (KNOWN, ["U1", "U2", "U3"], {"U1": "Ann"}),
        (KNOWN, ["U2", "U3"], {}),
        (KNOWN, [], {}),
        (NOTHING, ["U1"], {}),
        # The names found before stay when no more can be looked up.
        (UNREADABLE, ["U1", "U2"], {"U1": "Ann"}),
        (
            KnownNames(names={"U1": "Ann", "U3": "Bob", "U4": "Cy"}),
            ["U3", "U1"],
            {"U1": "Ann", "U3": "Bob"},
        ),
    ],
)
def test_names_of(known: KnownNames, user_ids: list[str], expected: dict[str, str]):
    assert names_of(known, user_ids) == expected


@pytest.mark.parametrize(
    ("known", "user_id", "expected"),
    [
        (KNOWN, "U1", False),
        (KNOWN, "U2", False),
        (KNOWN, "U3", True),
        (NOTHING, "U1", True),
        (UNREADABLE, "U3", False),
    ],
)
def test_is_worth_looking_up(known: KnownNames, user_id: str, expected: bool):
    assert is_worth_looking_up(known, user_id) is expected


@pytest.mark.parametrize(
    ("known", "user_id", "user", "expected"),
    [
        (
            KNOWN,
            "U3",
            {"profile": {"display_name": "Bob"}},
            KnownNames(names={"U1": "Ann", "U3": "Bob"}, unnamed=frozenset({"U2"})),
        ),
        (
            KNOWN,
            "U1",
            {"profile": {"display_name": "Anna"}},
            KnownNames(names={"U1": "Anna"}, unnamed=frozenset({"U2"})),
        ),
        # Somebody with no name filled in, and what is no user.
        (
            KNOWN,
            "U3",
            {"profile": {}},
            KnownNames(names={"U1": "Ann"}, unnamed=frozenset({"U2", "U3"})),
        ),
        (NOTHING, "U3", {"name": 42}, KnownNames(unnamed=frozenset({"U3"}))),
        (NOTHING, "U3", {}, KnownNames(unnamed=frozenset({"U3"}))),
        (NOTHING, "U3", None, KnownNames(unnamed=frozenset({"U3"}))),
        (NOTHING, "U3", "Bob", KnownNames(unnamed=frozenset({"U3"}))),
    ],
)
def test_with_user(known: KnownNames, user_id: str, user: object, expected: KnownNames):
    assert with_user(known, user_id, user) == expected


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        # The ID names nobody the bot can see.
        (
            _error({"ok": False, "error": "user_not_found"}),
            KnownNames(names={"U1": "Ann"}, unnamed=frozenset({"U2", "U3"})),
        ),
        # The bot may not look names up.
        (_error({"ok": False, "error": "missing_scope"}), UNREADABLE),
        # These may pass.
        (_error({"ok": False, "error": "ratelimited"}), KNOWN),
        (_error({}), KNOWN),
        (SlackApiError("no answer", None), KNOWN),
        (TimeoutError(), KNOWN),
    ],
)
def test_with_failure(error: Exception, expected: KnownNames):
    assert with_failure(KNOWN, "U3", error) == expected
