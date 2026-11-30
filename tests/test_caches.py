from __future__ import annotations

import pytest

from cobito._names import DisplayNames
from cobito._threads import ParentMentions

# --- DisplayNames ---------------------------------------------------------------


def test_nothing_is_known_before_anything_is_looked_up():
    names = DisplayNames()

    assert names.known(["U1", "U2"]) == {}
    assert names.to_look_up(["U1", "U2", "U1"]) == ["U1", "U2"]


def test_a_found_name_is_given_and_not_looked_up_again():
    names = DisplayNames()

    names.remember("U1", "iwamot")

    assert names.known(["U1", "U2"]) == {"U1": "iwamot"}
    assert names.to_look_up(["U1", "U2"]) == ["U2"]


def test_an_id_with_no_name_is_not_looked_up_again_and_not_given():
    names = DisplayNames()

    names.remember("U1", None)

    assert names.known(["U1"]) == {}
    assert names.to_look_up(["U1"]) == []


def test_an_id_that_names_nobody_is_not_looked_up_again():
    names = DisplayNames()

    names.remember_failure("U1", "user_not_found")

    assert names.to_look_up(["U1", "U2"]) == ["U2"]


@pytest.mark.parametrize(
    "error", ["ratelimited", "internal_error", "fatal_error", None]
)
def test_a_passing_failure_is_looked_up_again(error):
    names = DisplayNames()

    names.remember_failure("U1", error)

    assert names.to_look_up(["U1"]) == ["U1"]


def test_without_the_scope_nothing_is_looked_up_but_found_names_still_are_given():
    names = DisplayNames()
    names.remember("U1", "iwamot")

    names.remember_failure("U2", "missing_scope")

    assert names.to_look_up(["U1", "U2", "U3"]) == []
    assert names.known(["U1", "U2"]) == {"U1": "iwamot"}


def test_each_display_names_keeps_its_own():
    first, second = DisplayNames(), DisplayNames()

    first.remember("U1", "iwamot")
    first.remember_failure("U2", "missing_scope")

    assert second.known(["U1"]) == {}
    assert second.to_look_up(["U1", "U2"]) == ["U1", "U2"]


# --- ParentMentions -------------------------------------------------------------


def test_an_unchecked_thread_is_unknown():
    assert ParentMentions().get("C1", "1.1") is None


@pytest.mark.parametrize("mentioned", [True, False])
def test_what_was_found_for_a_thread_is_given_back(mentioned):
    mentions = ParentMentions()

    mentions.remember("C1", "1.1", mentioned)

    assert mentions.get("C1", "1.1") is mentioned
    assert mentions.get("C2", "1.1") is None
    assert mentions.get("C1", "2.2") is None


def test_the_oldest_thread_falls_out_once_it_is_full():
    mentions = ParentMentions(max_size=2)

    mentions.remember("C1", "1.1", True)
    mentions.remember("C1", "2.2", False)
    mentions.remember("C1", "3.3", True)

    assert mentions.get("C1", "1.1") is None
    assert mentions.get("C1", "2.2") is False
    assert mentions.get("C1", "3.3") is True


def test_finding_a_known_thread_again_makes_no_room():
    mentions = ParentMentions(max_size=2)
    mentions.remember("C1", "1.1", True)
    mentions.remember("C1", "2.2", False)

    mentions.remember("C1", "2.2", True)

    assert mentions.get("C1", "1.1") is True
    assert mentions.get("C1", "2.2") is True


def test_each_parent_mentions_keeps_its_own():
    first, second = ParentMentions(), ParentMentions()

    first.remember("C1", "1.1", True)

    assert second.get("C1", "1.1") is None
