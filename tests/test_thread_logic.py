from __future__ import annotations

from collections.abc import Callable, Mapping
from copy import deepcopy
from itertools import product

import pytest

from cobito._thread_logic import (
    OPENING_METADATA,
    build_reply_text,
    collect_user_ids,
    is_bot_reply,
    is_opening_post,
    pick_display_name,
    start_on_a_person,
)

BOT = "U0BOT0001"


def _text(
    reply: dict,
    *,
    display_names: Mapping[str, str] | None = None,
    rewrite: Callable[[str], str] | None = None,
) -> str:
    return build_reply_text(
        reply, bot_user_id=BOT, display_names=display_names, rewrite=rewrite
    )


# --- is_bot_reply ---------------------------------------------------------------


def test_only_the_bots_user_id_makes_a_bot_reply():
    assert is_bot_reply({"user": BOT}, BOT)
    assert not is_bot_reply({"user": "U0AAA"}, BOT)
    # A webhook's post carries no `user`, and an unknown bot ID claims nothing.
    assert not is_bot_reply({"username": "hook"}, BOT)
    assert not is_bot_reply({}, None)


@pytest.mark.parametrize(
    "extra, opening",
    [
        # Marked as one, wherever in a thread it is.
        ({"metadata": OPENING_METADATA}, True),
        ({"metadata": OPENING_METADATA, "thread_ts": "1.0", "ts": "2.0"}, True),
        # A thread's parent, from before openings were marked.
        ({"thread_ts": "1.0", "ts": "1.0"}, True),
        # A reply in a thread, one that recorded a cut among them.
        ({"thread_ts": "1.0", "ts": "2.0"}, False),
        (
            {
                "thread_ts": "1.0",
                "ts": "2.0",
                "metadata": {"event_type": "app_history"},
            },
            False,
        ),
        ({"metadata": "not a dict"}, False),
        ({}, False),
    ],
)
def test_an_opening_post_is_not_the_bots_own_words(extra, opening):
    posted = {"user": BOT, "text": "**Issues**", **extra}

    assert is_opening_post(posted, BOT) is opening
    assert is_bot_reply(posted, BOT) is not opening
    # Nobody in particular asked, so it is its words alone either way.
    assert _text(posted) == "**Issues**"
    # The same post by someone else is theirs.
    assert not is_opening_post({**posted, "user": "U0AAA"}, BOT)


# --- start_on_a_person --------------------------------------------------------------


def test_a_conversation_starts_on_the_first_that_is_not_the_bots():
    opening = {"user": BOT, "metadata": OPENING_METADATA}
    for count in range(1, 6):
        for replies in product(
            ({"user": BOT}, {"user": "U0AAA"}, opening), repeat=count
        ):
            kept = start_on_a_person(list(replies), bot_user_id=BOT)
            dropped = list(replies[: count - len(kept)])

            assert [*dropped, *kept] == list(replies)
            assert all(reply == {"user": BOT} for reply in dropped)
            assert kept[0] != {"user": BOT} or (
                len(kept) == 1 and len(dropped) == count - 1
            )


# --- speakers ---------------------------------------------------------------------


@pytest.mark.parametrize(
    "reply, expected",
    [
        ({"user": "U0123456", "text": "hello"}, "@U0123456: hello"),
        # Whoever is not an ID is a name already: an incoming webhook posts
        # under one.
        ({"username": "some-webhook", "text": "hi"}, "@some-webhook: hi"),
        # A message from nobody at all is its words alone.
        ({"text": "yo"}, "yo"),
    ],
)
def test_everyone_but_the_bot_speaks_behind_their_name(reply, expected):
    assert _text(reply) == expected


def test_the_bots_own_reply_carries_no_speaker():
    assert _text({"user": BOT, "text": "Done."}) == "Done."


@pytest.mark.parametrize("said", ["", " ", "\n\n"])
def test_a_bot_reply_of_whitespace_says_nothing(said):
    assert _text({"user": BOT, "text": said}) == ""


# --- names ------------------------------------------------------------------------


def test_everyone_is_said_by_name():
    result = _text(
        {"user": "U0AAA", "text": "<@U0BOT0001> ping <@U0BBB>"},
        display_names={"U0AAA": "iwamot", BOT: "Bot", "U0BBB": "taro"},
    )

    assert result == "@iwamot: @Bot ping @taro"


def test_an_id_with_no_name_is_written_as_the_id():
    assert (
        _text(
            {"user": "U0AAA", "text": "hi <@U0BBB>"}, display_names={"U0AAA": "iwamot"}
        )
        == "@iwamot: hi @U0BBB"
    )


@pytest.mark.parametrize(
    "written, expected",
    [
        ("<@U0BBB>", "@taro"),
        # The labelled form an older client wrote is left as it came.
        ("<@U0BBB|handle>", "<@U0BBB|handle>"),
        # Each of these says on its own what it points at, so each is left
        # as it came.
        ("<!here>", "<!here>"),
        ("<!channel>", "<!channel>"),
        ("<!subteam^S0123>", "<!subteam^S0123>"),
        ("<#C0123>", "<#C0123>"),
    ],
)
def test_only_a_person_is_written_as_a_name(written, expected):
    result = _text(
        {"user": "U0AAA", "text": f"see {written}"}, display_names={"U0BBB": "taro"}
    )

    assert result == f"@U0AAA: see {expected}"


def test_a_thread_is_read_for_who_it_mentions():
    replies = [
        {"user": "U0AAA", "text": "<@U0BOT0001> ask <@W0CCC> too"},
        {"user": "U0BBB", "text": "no mentions here"},
    ]

    assert collect_user_ids(replies, bot_user_id=BOT) == {
        "U0AAA",
        "U0BBB",
        BOT,
        "W0CCC",
    }


def test_the_files_in_a_reply_mention_nobody():
    replies = [
        {"user": "U0AAA", "text": "look", "files": [{"id": "F1", "name": "a.png"}]}
    ]

    assert collect_user_ids(replies, bot_user_id=BOT) == {"U0AAA"}


def test_a_mention_that_is_not_an_id_is_not_read_as_one():
    assert (
        collect_user_ids([{"username": "some-webhook", "text": "hi"}], bot_user_id=BOT)
        == set()
    )


# --- files ------------------------------------------------------------------------


@pytest.mark.parametrize(
    "file, line",
    [
        ({"name": "a.png"}, "[file: a.png]"),
        ({"title": "Plan", "name": "plan.pdf"}, "[file: Plan (plan.pdf)]"),
        ({"title": "plan.pdf", "name": "plan.pdf"}, "[file: plan.pdf]"),
        ({"title": "Plan"}, "[file: Plan]"),
        ({"title": "", "name": 42}, None),
        ("not a dict", None),
    ],
)
def test_a_file_is_named_under_its_title_and_name(file, line):
    result = _text({"user": "U0AAA", "text": "look", "files": [file]})

    assert result == ("@U0AAA: look" if line is None else f"@U0AAA: look\n\n{line}")


def test_the_files_of_a_reply_are_named_in_order_even_without_words():
    reply = {"user": BOT, "text": "", "files": [{"name": "a.png"}, {"name": "b.csv"}]}

    assert _text(reply) == "[file: a.png]\n[file: b.csv]"


def test_a_files_key_that_is_not_a_list_is_ignored():
    assert _text({"user": "U0AAA", "text": "hi", "files": "x"}) == "@U0AAA: hi"


# --- rewrite ----------------------------------------------------------------------


def test_rewrite_sees_the_words_and_files_before_the_speaker_and_names():
    seen: list[str] = []

    def rewrite(text: str) -> str:
        seen.append(text)
        return text.replace("secret", "[REDACTED]")

    reply = {"user": "U0AAA", "text": "<@U0BBB> the secret", "files": [{"name": "a"}]}
    result = _text(reply, display_names={"U0AAA": "iwamot"}, rewrite=rewrite)

    assert seen == ["<@U0BBB> the secret\n\n[file: a]"]
    assert result == "@iwamot: @U0BBB the [REDACTED]\n\n[file: a]"


def test_a_bot_reply_rewritten_to_whitespace_says_nothing():
    assert _text({"user": BOT, "text": "x"}, rewrite=lambda _: " ") == ""


def test_collect_user_ids_reads_what_rewrite_leaves():
    replies = [{"user": "U0AAA", "text": "<@U0BOT0001> hi <@U0BBB>"}]

    assert collect_user_ids(
        replies, bot_user_id=BOT, rewrite=lambda t: t.replace("<@U0BBB>", "")
    ) == {"U0AAA", BOT}


def test_replies_are_not_changed():
    reply = {"user": "U0AAA", "text": "hi", "files": [{"name": "a"}]}
    original = deepcopy(reply)

    _text(reply, display_names={"U0AAA": "iwamot"})
    collect_user_ids([reply], bot_user_id=BOT)

    assert reply == original


# --- pick_display_name --------------------------------------------------------------


def test_display_name_prefers_the_profile():
    user = {
        "name": "iwamot",
        "real_name": "Takashi Iwamoto",
        "profile": {"display_name": "iwamot-display", "real_name": "Takashi Iwamoto"},
    }

    assert pick_display_name(user) == "iwamot-display"


def test_display_name_falls_back_through_real_names():
    assert (
        pick_display_name({"profile": {"display_name": "", "real_name": "Takashi"}})
        == "Takashi"
    )
    assert (
        pick_display_name({"real_name": "Takashi", "profile": {"display_name": ""}})
        == "Takashi"
    )
    assert pick_display_name({"name": "iwamot", "profile": "x"}) == "iwamot"


def test_display_name_of_an_unreadable_user_is_none():
    assert pick_display_name("not a dict") is None
    assert pick_display_name({"name": "", "real_name": 42}) is None
