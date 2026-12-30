from __future__ import annotations

import re
from collections.abc import Mapping
from copy import deepcopy
from itertools import product

from cobito._replies_logic import (
    OPENING_METADATA,
    Masks,
    _behind_speaker,
    _file_line,
    _file_lines,
    _masked,
    _named,
    _said,
    _with_file_names,
    build_reply_text,
    collect_user_ids,
    is_bot_reply,
    is_opening_post,
    pick_display_name,
    start_on_a_person,
)

ABSENT = object()
BOT = "U0BOT0001"


def _text(
    reply: dict,
    *,
    display_names: Mapping[str, str] | None = None,
    masks: Masks = (),
) -> str:
    return build_reply_text(
        reply, bot_user_id=BOT, display_names=display_names, masks=masks
    )


# --- is_bot_reply / is_opening_post -----------------------------------------------


def test_a_post_of_the_bots_is_an_opening_or_its_own_words_and_no_one_elses_is():
    authors: tuple[dict, ...] = (
        {"user": BOT},
        {"user": "U0AAA"},
        {"username": "x"},
        {},
    )
    places: tuple[dict, ...] = (
        {},
        {"ts": "1.0"},
        {"ts": "2.0", "thread_ts": "1.0"},
        # A thread's parent, which tells an opening from before they were marked.
        {"ts": "1.0", "thread_ts": "1.0"},
    )
    marks: tuple[dict, ...] = (
        {},
        {"metadata": OPENING_METADATA},
        {"metadata": {"event_type": "app_history"}},
        {"metadata": None},
        {"metadata": "not a dict"},
    )
    for author, place, mark in product(authors, places, marks):
        reply = {"text": "**Issues**", **author, **place, **mark}
        opens = mark is marks[1] or place is places[3]
        by_bot = author is authors[0]

        assert is_opening_post(reply, BOT) == (by_bot and opens), reply
        assert is_bot_reply(reply, BOT) == (by_bot and not opens), reply
        # An unknown bot ID claims nothing.
        assert not is_opening_post(reply, None)
        assert not is_bot_reply(reply, None)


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


# --- what a reply says -------------------------------------------------------------

NAMES = {"U0AAA": "iwamot", BOT: "Bot", "U0BBB": "taro"}

# Who posted, and how they are said to speak. Whoever is not an ID is a name
# already: an incoming webhook posts under one.
SPEAKERS: list[tuple[dict, str]] = [
    ({"user": BOT}, ""),
    ({"user": "U0AAA"}, "@iwamot: "),
    ({"user": "U0123456"}, "@U0123456: "),
    ({"username": "some-webhook"}, "@some-webhook: "),
    ({}, ""),
]
# What was typed, how it is read, and whom it mentions.
WORDS: list[tuple[str, str, set[str]]] = [
    ("", "", set()),
    ("hello", "hello", set()),
    (f"<@{BOT}> ping <@U0BBB>", "@Bot ping @taro", {BOT, "U0BBB"}),
    # Nobody's name is known.
    ("ask <@W0CCC> too", "ask @W0CCC too", {"W0CCC"}),
    # The labelled form an older client wrote is left as it came, and so is
    # what says on its own what it points at.
    ("see <@U0BBB|handle>", "see <@U0BBB|handle>", set()),
    ("see <!here>", "see <!here>", set()),
    ("see <!subteam^S0123>", "see <!subteam^S0123>", set()),
    ("see <#C0123>", "see <#C0123>", set()),
]
# A file of a Slack Connect channel, as an event tells it.
UNTOLD = {
    "id": "F123ABC456",
    "mode": "file_access",
    "file_access": "check_file_info",
    "created": 0,
    "timestamp": 0,
    "user": "",
}
# A file, and how it is named.
FILES: list[tuple[object, str | None]] = [
    ({"id": "F1", "name": "a.png"}, "[file: a.png]"),
    ({"title": "Plan", "name": "plan.pdf"}, "[file: Plan (plan.pdf)]"),
    ({"title": "plan.pdf", "name": "plan.pdf"}, "[file: plan.pdf]"),
    ({"title": "Plan"}, "[file: Plan]"),
    ({"title": None, "name": "a.png"}, "[file: a.png]"),
    ({"title": 42, "name": "a.png"}, "[file: a.png]"),
    # One an app keeps outside Slack, which is never downloaded.
    ({"title": "Spec", "mode": "external", "is_external": True}, "[file: Spec]"),
    ({"title": "", "name": None}, None),
    ({"title": "", "name": 42}, None),
    # One deleted since, which the thread shows nothing of.
    ({"id": "F1", "mode": "tombstone"}, None),
    # One an event tells by its ID alone, which could not be looked up.
    (UNTOLD, "[file: F123ABC456]"),
    ("not a dict", None),
]


def _replies():
    """Replies, with how each speaks, what it says, and whom that mentions."""
    attached: list[tuple[object, list[str]]] = [("x", []), (None, [])]
    for count in range(3):
        for files in product(FILES, repeat=count):
            attached.append(([f for f, _ in files], [n for _, n in files if n]))
    for (author, speaker), (text, read, mentions) in product(SPEAKERS, WORDS):
        for files, lines in attached:
            said = "\n\n".join(part for part in (read, "\n".join(lines)) if part)
            yield {**author, "text": text, "files": files}, speaker, said, mentions


def test_a_reply_is_its_words_and_files_by_name_behind_who_said_them():
    for reply, speaker, said, _ in _replies():
        before = deepcopy(reply)

        assert _text(reply, display_names=NAMES) == speaker + said, reply
        assert reply == before


def test_a_thread_mentions_its_speakers_and_those_they_name():
    everyone: set[str] = set()
    replies = []
    for reply, _, _, mentions in _replies():
        # The bot's own reply is not put behind its name.
        speakers = {reply["user"]} - {BOT} if "user" in reply else set()
        found = collect_user_ids([reply], bot_user_id=BOT)

        assert found == mentions | speakers, reply
        everyone |= found
        replies.append(reply)
    assert collect_user_ids(replies, bot_user_id=BOT) == everyone
    # Whom a mask mentions is what counts.
    said = [{"user": BOT, "text": "<@U0AAA>"}]
    masks = [(re.compile("<@U0AAA>"), "<@U0BBB>")]
    assert collect_user_ids(said, bot_user_id=BOT, masks=masks) == {"U0BBB"}
    assert collect_user_ids([], bot_user_id=BOT) == set()


def test_masks_change_the_words_and_files_and_nothing_else():
    # Every character, so that whatever is not the words stays to be seen.
    masks = [(re.compile(r"[^\n]+"), "[X]")]
    for reply, speaker, said, _ in _replies():
        masked = re.sub(r"[^\n]+", "[X]", said)
        assert _text(reply, display_names=NAMES, masks=masks) == speaker + masked, reply
        # Mentions are still in Slack's form when a mask is applied.
        ping = [(re.compile(r"<@(\w+)>"), "someone")]
        assert "@taro" not in _text(reply, display_names=NAMES, masks=ping)


def test_each_mask_is_put_in_as_written_for_what_its_pattern_finds():
    words, stand_ins = ("one", "two", "", "one two one"), ("[X]", "", r"\1\g<9>", "two")
    for text, one, two in product(words, stand_ins, stand_ins):
        assert _masked(text, []) == text
        assert _masked(text, [(re.compile("one"), one)]) == text.replace("one", one)
        # The next one is applied to what the one before made.
        masks = [(re.compile("one"), one), (re.compile("two"), two)]
        assert _masked(text, masks) == text.replace("one", one).replace("two", two)


def test_a_reply_of_whitespace_says_nothing_but_its_speaker():
    for (author, speaker), blank in product(SPEAKERS, ("", " ", "\n\n")):
        hidden = [(re.compile("x"), blank)]
        for reply, masks in (
            ({**author, "text": blank}, []),
            ({**author, "text": "x"}, hidden),
        ):
            assert _text(reply, display_names=NAMES, masks=masks).strip() == (
                speaker.strip()
            )
        if author.get("user") == BOT:
            # Not even whitespace: some models refuse a text of nothing else.
            assert _text({**author, "text": "x"}, masks=hidden) == ""


# --- pick_display_name --------------------------------------------------------------


def test_the_name_shown_is_the_first_there_is_from_the_profile_down():
    values = (ABSENT, "", None, 42, "x")
    for shown in product(values, repeat=4):
        display_name, profile_name, real_name, name = (
            f"{value}{place}" if value == "x" else value
            for place, value in enumerate(shown)
        )
        profile = _present(display_name=display_name, real_name=profile_name)
        top = _present(real_name=real_name, name=name)
        usable = [f"x{place}" for place, value in enumerate(shown) if value == "x"]

        assert pick_display_name({**top, "profile": profile}) == (
            usable[0] if usable else None
        ), shown
        # Without a profile, from the rest.
        rest = [n for n in usable if n in top.values()]
        for unreadable in ({}, {"profile": None}, {"profile": {}}, {"profile": "x"}):
            assert pick_display_name({**top, **unreadable}) == (
                rest[0] if rest else None
            )


def test_what_is_not_a_user_has_no_name():
    for user in (None, "not a dict", ["x"], {}):
        assert pick_display_name(user) is None


def _present(**fields: object) -> dict:
    return {key: value for key, value in fields.items() if value is not ABSENT}


# --- the parts of what a reply says, each on its own ------------------------------


def test_files_are_named_in_order_and_those_without_a_name_left_out():
    for count in range(4):
        for files in product(FILES, repeat=count):
            lines = _file_lines({"files": [file for file, _ in files]})
            assert lines == [line for _, line in files if line is not None]
    for reply in ({}, {"files": None}, {"files": []}, {"files": "x"}):
        assert _file_lines(reply) == []


def test_the_words_come_first_and_the_files_in_a_paragraph_under_them():
    for (file, line), spoken in product(FILES, ("", "hello", "two\nlines")):
        said = _with_file_names({"files": [file]}, spoken)
        assert said.split("\n\n") == ([p for p in (spoken, line) if p] or [""])
        assert _with_file_names({}, spoken) == spoken


def test_a_speaker_is_mentioned_by_id_or_named_and_nobody_is_neither():
    for text in ("", "hello", "<@U0BBB> hi"):
        for speaker in ("U0AAA", "W0CCC", BOT):
            for reply in ({"user": speaker}, {"user": speaker, "username": "x"}):
                assert _behind_speaker(reply, text) == f"<@{speaker}>: {text}"
        for name in ("some-webhook", "U", "u0aaa", "U0AAA B"):
            assert _behind_speaker({"username": name}, text) == f"@{name}: {text}"
        for reply in (
            {},
            {"user": None},
            {"user": 1},
            {"username": None},
            {"username": 1},
        ):
            assert _behind_speaker(reply, text) == text


def test_every_mention_is_named_and_none_is_left_to_notify():
    pieces = ["hi ", "<@U0AAA>", "<@W0CCC>", "<!here>", "@U0AAA ", "<@U0BBB|handle>"]
    read = {"<@U0AAA>": "@iwamot", "<@W0CCC>": "@W0CCC"}
    for count in range(4):
        for parts in product(pieces, repeat=count):
            said = "".join(parts)
            assert _named(said, NAMES) == "".join(read.get(p, p) for p in parts)
            # Named once, there is nothing more to name.
            assert _named(_named(said, NAMES), {}) == _named(said, NAMES)


def test_what_is_said_keeps_its_mentions_as_slack_writes_them():
    # What each speaks behind, for `_named` to name.
    behind = ["", "<@U0AAA>: ", "<@U0123456>: ", "@some-webhook: ", ""]
    before = {speaker: b for (_, speaker), b in zip(SPEAKERS, behind, strict=True)}
    read_as = {text: read for text, read, _ in WORDS}
    for reply, speaker, said, _ in _replies():
        words = reply["text"] + said.removeprefix(read_as[reply["text"]])
        assert _said(reply, BOT, ()) == before[speaker] + words, reply
        # Masks are applied to the words alone, not to who said them.
        masks = [(re.compile(r"(?s).+"), "masked")]
        assert _said(reply, BOT, masks) == before[speaker] + ("masked" if words else "")


def test_a_file_is_named_by_title_and_name_or_whichever_there_is():
    lookup = "check_file_info"
    for name, title in product(("a.png", "", None, 42), ("A", "a.png", "", None, 42)):
        for access in ("visible", lookup):
            file = {"id": "F1", "name": name, "title": title, "file_access": access}
            line = _file_line(file)
            names = [text for text in (title, name) if isinstance(text, str) and text]
            if names:
                assert line is not None
                assert all(text in line for text in names)
                assert line.count("a.png") <= 1
            else:
                assert line == ("[file: F1]" if access == lookup else None)
    for unknown in ({}, {"id": None}, {"id": 1}, {"id": ""}):
        assert _file_line({**unknown, "file_access": lookup}) is None
