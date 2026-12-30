from __future__ import annotations

from copy import deepcopy
from itertools import permutations, product

from test_events_logic import AUTHORS, BOT, TEXTS

from cobito._threads_logic import (
    awaits_file_info,
    build_reply_from_post,
    file_as_told,
    parent_is_bots,
    with_files,
    with_newest,
)


def test_a_thread_is_the_bots_by_its_parent_alone():
    posts = [
        ({**fields, "text": text}, author == "the bot" or mentions)
        for (author, fields), (text, mentions) in product(
            AUTHORS.items(), TEXTS.items()
        )
    ]
    for (parent, bots), (other, _) in product(posts, repeat=2):
        for read in ([parent], [parent, other]):
            assert parent_is_bots(BOT, read) == bots, read
            assert not parent_is_bots(None, read)
    assert not parent_is_bots(BOT, [])


def test_a_post_becomes_the_reply_that_opens_a_thread_with_all_it_shows():
    shown = {
        "text": "hi",
        "blocks": [{"type": "rich_text", "elements": []}],
        "attachments": [{"text": "forwarded"}],
        "files": [{"id": "F1"}],
        "bot_id": "B1",
    }
    for kept in product((False, True), repeat=len(shown)):
        fields = {
            k: v for (k, v), keep in zip(shown.items(), kept, strict=True) if keep
        }
        payload = {"type": "message", "ts": "1.1", **fields}
        before = deepcopy(payload)

        reply = build_reply_from_post(payload, "U0AAA")

        assert payload == before
        assert reply.pop("user") == "U0AAA"
        # What the post leaves out reads as none.
        assert reply == {**dict.fromkeys(shown), **fields}


def test_the_newest_things_are_kept_and_the_oldest_let_go():
    for size, count in product(range(1, 4), range(6)):
        for keys in permutations(range(count)):
            kept: dict[int, str] = {}
            for key in keys:
                before = dict(kept)
                more = with_newest(kept, key, f"thing {key}", size=size)
                assert kept == before
                kept = more
            assert kept == {key: f"thing {key}" for key in keys[-size:]}
            # One that is there already takes no room from another.
            for key in kept:
                again = with_newest(kept, key, "changed", size=size)
                assert again == {**kept, key: "changed"}


def test_what_was_found_out_about_the_files_replaces_them_alone():
    for reply in ({"text": "a"}, {"text": "a", "files": [{"id": "F1"}]}):
        before = deepcopy(reply)
        for files in ([], [{"id": "F1", "name": "a.png"}]):
            assert with_files(reply, files) == {"text": "a", "files": files}
        assert reply == before


def test_a_file_is_as_slack_told_or_as_it_came_when_nothing_was_told():
    for file in ({"id": "F1"}, {"id": "F1", "name": "a.png"}):
        for told in ({"id": "F1", "name": "b.png"}, {}):
            assert file_as_told(file, told) == told
        for nothing in (None, "x", 1, True, ["name"], []):
            assert file_as_told(file, nothing) == file


def test_only_a_file_told_by_its_id_alone_awaits_its_info():
    # As Slack's event tells one first shared in a Slack Connect channel.
    assert awaits_file_info({"id": "F1", "file_access": "check_file_info"})
    others: tuple[object, ...] = (
        {"id": "F1", "mode": "hosted", "file_access": "visible"},
        {"id": "F1", "mode": "tombstone"},
        {"id": "F1", "name": "a.png"},
        {"file_access": "check_file_info"},
        *({"id": odd, "file_access": "check_file_info"} for odd in (None, 1, ["F1"])),
        {},
        "check_file_info",
        ["file_access"],
        None,
    )
    for file in others:
        assert not awaits_file_info(file)
