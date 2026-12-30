from __future__ import annotations

import re

import pytest

from cobito._replies_logic import (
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

BOT = "U0BOT0001"
OPENING = {"event_type": "cobito_opening", "event_payload": {}}


@pytest.mark.parametrize(
    ("reply", "bot_user_id", "expected"),
    [
        # Its metadata says so.
        ({"user": BOT, "metadata": OPENING}, BOT, True),
        (
            {"user": BOT, "ts": "2.0", "thread_ts": "1.0", "metadata": OPENING},
            BOT,
            True,
        ),
        # A thread's parent, which tells an opening from before they were marked.
        ({"user": BOT, "ts": "1.0", "thread_ts": "1.0"}, BOT, True),
        (
            {"user": BOT, "ts": "1.0", "thread_ts": "1.0", "metadata": None},
            BOT,
            True,
        ),
        # The bot's own words.
        ({"user": BOT}, BOT, False),
        ({"user": BOT, "ts": "1.0"}, BOT, False),
        ({"user": BOT, "ts": "2.0", "thread_ts": "1.0"}, BOT, False),
        ({"user": BOT, "metadata": {"event_type": "app_history"}}, BOT, False),
        ({"user": BOT, "metadata": None}, BOT, False),
        ({"user": BOT, "metadata": "not a dict"}, BOT, False),
        # Someone else's, whatever it carries.
        ({"user": "U0AAA", "metadata": OPENING}, BOT, False),
        ({"user": "U0AAA", "ts": "1.0", "thread_ts": "1.0"}, BOT, False),
        ({"username": "x", "metadata": OPENING}, BOT, False),
        ({"metadata": OPENING}, BOT, False),
        # An unknown bot ID claims nothing.
        ({"user": BOT, "metadata": OPENING}, None, False),
        ({"metadata": OPENING}, None, False),
    ],
)
def test_is_opening_post(reply: dict, bot_user_id: str | None, expected: bool):
    assert is_opening_post(reply, bot_user_id) is expected


@pytest.mark.parametrize(
    ("reply", "bot_user_id", "expected"),
    [
        ({"user": BOT}, BOT, True),
        ({"user": BOT, "ts": "1.0"}, BOT, True),
        ({"user": BOT, "ts": "2.0", "thread_ts": "1.0"}, BOT, True),
        ({"user": BOT, "metadata": {"event_type": "app_history"}}, BOT, True),
        ({"user": BOT, "metadata": None}, BOT, True),
        ({"user": BOT, "metadata": "not a dict"}, BOT, True),
        # An opening is what someone outside Slack said.
        ({"user": BOT, "metadata": OPENING}, BOT, False),
        ({"user": BOT, "ts": "1.0", "thread_ts": "1.0"}, BOT, False),
        # Someone else's.
        ({"user": "U0AAA"}, BOT, False),
        ({"username": "x"}, BOT, False),
        ({}, BOT, False),
        # An unknown bot ID claims nothing.
        ({"user": BOT}, None, False),
        ({}, None, False),
    ],
)
def test_is_bot_reply(reply: dict, bot_user_id: str | None, expected: bool):
    assert is_bot_reply(reply, bot_user_id) is expected


PERSONS = {"user": "U0AAA", "text": "hi"}
BOTS = {"user": BOT, "text": "one"}
BOTS_NEXT = {"user": BOT, "text": "two"}
OPENS = {"user": BOT, "text": "asked", "metadata": OPENING}


@pytest.mark.parametrize(
    ("replies", "expected"),
    [
        ([PERSONS, BOTS], [PERSONS, BOTS]),
        ([BOTS, PERSONS, BOTS_NEXT], [PERSONS, BOTS_NEXT]),
        ([BOTS, BOTS_NEXT, PERSONS], [PERSONS]),
        # An opening is no reply of the bot's.
        ([OPENS, BOTS], [OPENS, BOTS]),
        ([BOTS, OPENS, PERSONS], [OPENS, PERSONS]),
        # The newest is kept whoever wrote it.
        ([BOTS, BOTS_NEXT], [BOTS_NEXT]),
        ([BOTS], [BOTS]),
        ([], []),
    ],
)
def test_start_on_a_person(replies: list[dict], expected: list[dict]):
    assert start_on_a_person(replies, bot_user_id=BOT) == expected


NAMES = {"U0AAA": "iwamot", BOT: "Bot", "U0BBB": "taro"}
# A file of a Slack Connect channel, as an event tells it.
UNTOLD = {
    "id": "F123ABC456",
    "mode": "file_access",
    "file_access": "check_file_info",
    "created": 0,
    "timestamp": 0,
    "user": "",
}
PICTURE = {"id": "F1", "name": "a.png"}
PLAN = {"title": "Plan", "name": "plan.pdf"}
DELETED = {"id": "F1", "mode": "tombstone"}
# Every character, so that whatever is not the words stays to be seen.
EVERYTHING = [(re.compile(r"[^\n]+"), "[X]")]
X_TO_SPACE = [(re.compile("x"), " ")]
X_TO_NOTHING = [(re.compile("x"), "")]


@pytest.mark.parametrize(
    ("reply", "display_names", "masks", "expected"),
    [
        # Who said it goes first, but for the bot, and for nobody.
        ({"user": "U0AAA", "text": "hello"}, NAMES, (), "@iwamot: hello"),
        ({"user": BOT, "text": "hello"}, NAMES, (), "hello"),
        ({"text": "hello"}, NAMES, (), "hello"),
        # An incoming webhook posts under a name.
        ({"username": "some-hook", "text": "hello"}, NAMES, (), "@some-hook: hello"),
        # Nobody's name is known.
        ({"user": "U0123456", "text": "hello"}, NAMES, (), "@U0123456: hello"),
        ({"user": "U0AAA", "text": "<@W0CCC>"}, {}, (), "@U0AAA: @W0CCC"),
        ({"user": "U0AAA", "text": "<@W0CCC>"}, None, (), "@U0AAA: @W0CCC"),
        # Those mentioned are named.
        ({"text": f"<@{BOT}> ping <@U0BBB>"}, NAMES, (), "@Bot ping @taro"),
        # The labelled form an older client wrote is left as it came, and so is
        # what says on its own what it points at.
        ({"text": "see <@U0BBB|handle>"}, NAMES, (), "see <@U0BBB|handle>"),
        ({"text": "see <!here>"}, NAMES, (), "see <!here>"),
        ({"text": "see <!subteam^S0123>"}, NAMES, (), "see <!subteam^S0123>"),
        ({"text": "see <#C0123>"}, NAMES, (), "see <#C0123>"),
        # Files are named under the words.
        (
            {"user": "U0AAA", "text": "hello", "files": [PICTURE, DELETED, PLAN]},
            NAMES,
            (),
            "@iwamot: hello\n\n[file: a.png]\n[file: Plan (plan.pdf)]",
        ),
        ({"user": BOT, "text": "", "files": [PICTURE]}, NAMES, (), "[file: a.png]"),
        ({"user": BOT, "text": "hello", "files": None}, NAMES, (), "hello"),
        ({"user": BOT, "text": "hello", "files": "x"}, NAMES, (), "hello"),
        # Masks change the words and files and nothing else.
        (
            {"user": "U0AAA", "text": "hello", "files": [PICTURE]},
            NAMES,
            EVERYTHING,
            "@iwamot: [X]\n\n[X]",
        ),
        # Mentions are still in Slack's form when a mask is applied.
        (
            {"user": "U0AAA", "text": "hi <@U0BBB>"},
            NAMES,
            [(re.compile(r"<@(\w+)>"), "someone")],
            "@iwamot: hi someone",
        ),
        # Saying nothing leaves the speaker.
        ({"user": "U0AAA", "text": ""}, NAMES, (), "@iwamot: "),
        ({"username": "some-hook", "text": ""}, NAMES, (), "@some-hook: "),
        ({"user": "U0AAA", "text": "x"}, NAMES, X_TO_SPACE, "@iwamot:  "),
        # Not even whitespace: some models refuse a text of nothing else.
        ({"user": BOT, "text": ""}, NAMES, (), ""),
        ({"user": BOT, "text": " "}, NAMES, (), ""),
        ({"user": BOT, "text": "\n\n"}, NAMES, (), ""),
        ({"user": BOT, "text": "x"}, NAMES, X_TO_SPACE, ""),
        ({"text": ""}, NAMES, (), ""),
        ({"text": "x"}, NAMES, X_TO_NOTHING, ""),
        ({"text": "x"}, NAMES, X_TO_SPACE, ""),
    ],
)
def test_build_reply_text(
    reply: dict, display_names: dict[str, str] | None, masks: Masks, expected: str
):
    said = build_reply_text(
        reply, bot_user_id=BOT, display_names=display_names, masks=masks
    )

    assert said == expected


@pytest.mark.parametrize(
    ("replies", "masks", "expected"),
    [
        ([{"user": "U0AAA", "text": "hello"}], (), {"U0AAA"}),
        (
            [{"user": "U0AAA", "text": "<@U0BBB> <@W0CCC>"}],
            (),
            {"U0AAA", "U0BBB", "W0CCC"},
        ),
        ([{"user": "U0AAA", "text": "<@U0AAA>"}], (), {"U0AAA"}),
        # The bot's own reply is not put behind its name, but it can be named.
        ([{"user": BOT, "text": "hello <@U0BBB>"}], (), {"U0BBB"}),
        ([{"user": "U0AAA", "text": f"<@{BOT}>"}], (), {"U0AAA", BOT}),
        # What names nobody by an ID.
        ([{"username": "some-hook", "text": "hello"}], (), set()),
        ([{"text": "<@U0BBB|handle> <!here> <!subteam^S0123> <#C0123>"}], (), set()),
        # Those of every reply.
        (
            [
                {"user": "U0AAA", "text": "hello"},
                {"user": BOT, "text": "<@U0BBB>"},
                {"user": "U0123456", "text": ""},
            ],
            (),
            {"U0AAA", "U0BBB", "U0123456"},
        ),
        # Whom a mask mentions is what counts.
        (
            [{"user": BOT, "text": "<@U0AAA>"}],
            [(re.compile("<@U0AAA>"), "<@U0BBB>")],
            {"U0BBB"},
        ),
        ([], (), set()),
    ],
)
def test_collect_user_ids(replies: list[dict], masks: Masks, expected: set[str]):
    assert collect_user_ids(replies, bot_user_id=BOT, masks=masks) == expected


@pytest.mark.parametrize(
    ("user", "expected"),
    [
        # The first there is, from the profile down.
        (
            {
                "name": "d",
                "real_name": "c",
                "profile": {"display_name": "a", "real_name": "b"},
            },
            "a",
        ),
        (
            {
                "name": "d",
                "real_name": "c",
                "profile": {"display_name": "", "real_name": "b"},
            },
            "b",
        ),
        ({"name": "d", "real_name": "c", "profile": {"display_name": None}}, "c"),
        ({"name": "d", "real_name": "c", "profile": {"real_name": 42}}, "c"),
        ({"name": "d", "real_name": "", "profile": {}}, "d"),
        ({"name": "d", "real_name": 42, "profile": {}}, "d"),
        ({"name": "d", "profile": {"display_name": 42, "real_name": None}}, "d"),
        # Without a profile, from the rest.
        ({"name": "d", "real_name": "c"}, "c"),
        ({"name": "d", "profile": None}, "d"),
        ({"name": "d", "profile": "x"}, "d"),
        # There is none.
        (
            {
                "name": "",
                "real_name": "",
                "profile": {"display_name": "", "real_name": ""},
            },
            None,
        ),
        ({"name": 42, "real_name": None}, None),
        ({}, None),
        # What is not a user.
        (None, None),
        ("not a dict", None),
        (["x"], None),
    ],
)
def test_pick_display_name(user: object, expected: str | None):
    assert pick_display_name(user) == expected


ONE = re.compile("one")
TWO = re.compile("two")


@pytest.mark.parametrize(
    ("text", "masks", "expected"),
    [
        ("one two one", [(ONE, "[X]")], "[X] two [X]"),
        ("one two one", [(ONE, "")], " two "),
        ("two", [(ONE, "[X]")], "two"),
        ("", [(ONE, "[X]")], ""),
        ("one", [], "one"),
        # A mask is put in as written.
        ("one", [(ONE, r"\1\g<9>")], r"\1\g<9>"),
        # The next one is applied to what the one before made.
        ("one two", [(ONE, "two"), (TWO, "[X]")], "[X] [X]"),
        ("one two", [(TWO, "[X]"), (ONE, "two")], "two [X]"),
    ],
)
def test_masked(text: str, masks: Masks, expected: str):
    assert _masked(text, masks) == expected


@pytest.mark.parametrize(
    ("reply", "masks", "expected"),
    [
        # Mentions stay as Slack writes them, the speaker's too.
        ({"user": "U0AAA", "text": "hi <@U0BBB>"}, (), "<@U0AAA>: hi <@U0BBB>"),
        ({"user": BOT, "text": "hi <@U0BBB>"}, (), "hi <@U0BBB>"),
        ({"username": "some-hook", "text": "hi"}, (), "@some-hook: hi"),
        ({"text": "hi"}, (), "hi"),
        (
            {"user": "U0AAA", "text": "hi", "files": [PICTURE]},
            (),
            "<@U0AAA>: hi\n\n[file: a.png]",
        ),
        # Masks are applied to the words alone, not to who said them.
        (
            {"user": "U0AAA", "text": "hi", "files": [PICTURE]},
            EVERYTHING,
            "<@U0AAA>: [X]\n\n[X]",
        ),
        ({"username": "some-hook", "text": "hi"}, EVERYTHING, "@some-hook: [X]"),
        ({"user": "U0AAA", "text": ""}, EVERYTHING, "<@U0AAA>: "),
        # Whitespace alone says nothing.
        ({"user": BOT, "text": "x"}, X_TO_SPACE, ""),
        ({"user": BOT, "text": ""}, (), ""),
    ],
)
def test_said(reply: dict, masks: Masks, expected: str):
    assert _said(reply, BOT, masks) == expected


@pytest.mark.parametrize(
    ("reply", "text", "expected"),
    [
        ({"user": "U0AAA"}, "hello", "<@U0AAA>: hello"),
        ({"user": "W0CCC"}, "<@U0BBB> hi", "<@W0CCC>: <@U0BBB> hi"),
        ({"user": "U0AAA", "username": "x"}, "", "<@U0AAA>: "),
        # What is no ID is a name already.
        ({"username": "some-hook"}, "hello", "@some-hook: hello"),
        ({"username": "U0AAA B"}, "hello", "@U0AAA B: hello"),
        ({"username": "u0aaa"}, "hello", "@u0aaa: hello"),
        ({"username": "U"}, "", "@U: "),
        # Nobody.
        ({}, "hello", "hello"),
        ({"user": None}, "hello", "hello"),
        ({"user": 1}, "hello", "hello"),
        ({"username": None}, "hello", "hello"),
        ({"username": 1}, "", ""),
    ],
)
def test_behind_speaker(reply: dict, text: str, expected: str):
    assert _behind_speaker(reply, text) == expected


@pytest.mark.parametrize(
    ("reply", "spoken", "expected"),
    [
        ({"files": [PICTURE]}, "hello", "hello\n\n[file: a.png]"),
        (
            {"files": [PICTURE, PLAN]},
            "two\nlines",
            "two\nlines\n\n[file: a.png]\n[file: Plan (plan.pdf)]",
        ),
        ({"files": [PICTURE]}, "", "[file: a.png]"),
        ({"files": [DELETED]}, "hello", "hello"),
        ({"files": [DELETED]}, "", ""),
        ({}, "two\nlines", "two\nlines"),
        ({}, "", ""),
    ],
)
def test_with_file_names(reply: dict, spoken: str, expected: str):
    assert _with_file_names(reply, spoken) == expected


@pytest.mark.parametrize(
    ("reply", "expected"),
    [
        # In order, those without a name left out.
        (
            {"files": [PLAN, DELETED, "not a dict", PICTURE, UNTOLD]},
            ["[file: Plan (plan.pdf)]", "[file: a.png]", "[file: F123ABC456]"],
        ),
        ({"files": [PICTURE, PICTURE]}, ["[file: a.png]", "[file: a.png]"]),
        ({"files": [DELETED]}, []),
        ({"files": []}, []),
        ({"files": None}, []),
        ({"files": "x"}, []),
        ({}, []),
    ],
)
def test_file_lines(reply: dict, expected: list[str]):
    assert _file_lines(reply) == expected


@pytest.mark.parametrize(
    ("file", "expected"),
    [
        ({"id": "F1", "name": "a.png"}, "[file: a.png]"),
        ({"title": "Plan", "name": "plan.pdf"}, "[file: Plan (plan.pdf)]"),
        ({"title": "plan.pdf", "name": "plan.pdf"}, "[file: plan.pdf]"),
        ({"title": "Plan"}, "[file: Plan]"),
        ({"title": "Plan", "name": ""}, "[file: Plan]"),
        ({"title": "Plan", "name": 42}, "[file: Plan]"),
        ({"title": "", "name": "a.png"}, "[file: a.png]"),
        ({"title": None, "name": "a.png"}, "[file: a.png]"),
        ({"title": 42, "name": "a.png"}, "[file: a.png]"),
        # One an app keeps outside Slack, which is never downloaded.
        ({"title": "Spec", "mode": "external", "is_external": True}, "[file: Spec]"),
        # One an event tells by its ID alone, which could not be looked up.
        (UNTOLD, "[file: F123ABC456]"),
        ({**UNTOLD, "title": "", "name": None}, "[file: F123ABC456]"),
        ({**UNTOLD, "name": "a.png"}, "[file: a.png]"),
        # Nothing names it.
        ({"id": "F1", "title": "", "name": None}, None),
        ({"id": "F1", "title": 42, "name": 42, "file_access": "visible"}, None),
        ({"file_access": "check_file_info"}, None),
        ({"id": None, "file_access": "check_file_info"}, None),
        ({"id": 1, "file_access": "check_file_info"}, None),
        ({"id": "", "file_access": "check_file_info"}, None),
        # One deleted since, which the thread shows nothing of.
        ({"id": "F1", "mode": "tombstone"}, None),
        ({}, None),
    ],
)
def test_file_line(file: dict, expected: str | None):
    assert _file_line(file) == expected


@pytest.mark.parametrize(
    ("said", "expected"),
    [
        ("<@U0AAA>: hi <@U0BBB>", "@iwamot: hi @taro"),
        ("<@U0AAA><@U0AAA>", "@iwamot@iwamot"),
        # Without a name, no mention is left either.
        ("ask <@W0CCC>", "ask @W0CCC"),
        # What is no mention of a person by an ID.
        ("@U0AAA", "@U0AAA"),
        ("<@U0BBB|handle>", "<@U0BBB|handle>"),
        ("<!here>", "<!here>"),
        ("", ""),
    ],
)
def test_named(said: str, expected: str):
    assert _named(said, NAMES) == expected
