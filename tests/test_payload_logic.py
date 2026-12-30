from __future__ import annotations

import re

import pytest

from cobito._files_logic import FileToFetch, Modality
from cobito._payload_logic import (
    _attached_bytes,
    _file_ids_of,
    _file_sizes_by_id,
    _listed_in,
    _modalities_past_slots,
    _within_bytes,
    _within_slots,
    _without_last_file_of,
    _without_oldest_file_in,
    compact_to_payload_budget,
    file_payload_bytes,
    reply_payload_bytes,
)
from cobito._replies_logic import Masks


def _to_fetch(file_id: str, modality: Modality) -> FileToFetch:
    return FileToFetch(
        file_id=file_id,
        url=f"https://files.slack.com/{file_id}",
        modality=modality,
        format="png",
        name=None,
        editable=False,
    )


@pytest.mark.parametrize(
    ("size", "overhead_bytes", "expected"),
    [
        # Base64 writes three bytes as four characters, and fills up the last.
        (0, 0, 0),
        (1, 0, 4),
        (3, 0, 4),
        (4, 0, 8),
        (6, 0, 8),
        (0, 320, 320),
        (4, 7, 15),
    ],
)
def test_file_payload_bytes(size: int, overhead_bytes: int, expected: int):
    assert file_payload_bytes(size, overhead_bytes=overhead_bytes) == expected


@pytest.mark.parametrize(
    ("reply", "display_names", "masks", "expected"),
    [
        # 64 bytes go around the text, for the role and the lists.
        ({"user": "U0BOT", "text": ""}, {}, (), len('""') + 64),
        ({"user": "U0BOT", "text": "a/b"}, {}, (), len('"a/b"') + 64),
        # The text is sent as ASCII JSON.
        ({"user": "U0BOT", "text": 'a"\\\nb'}, {}, (), len(r'"a\"\\\nb"') + 64),
        ({"user": "U0BOT", "text": "あ😀"}, {}, (), len(r'"\u3042\ud83d\ude00"') + 64),
        # A person's goes behind their name, or their ID without one.
        ({"user": "U0AAA", "text": "hi"}, {}, (), len('"@U0AAA: hi"') + 64),
        (
            {"user": "U0AAA", "text": "hi"},
            {"U0AAA": "岩"},
            (),
            len(r'"@\u5ca9: hi"') + 64,
        ),
        # It is what the reply reads as Markdown that counts.
        ({"user": "U0AAA", "text": "*hi*"}, {}, (), len('"@U0AAA: **hi**"') + 64),
        # And what stands in for a masked word.
        (
            {"user": "U0BOT", "text": "secret"},
            {},
            [(re.compile("secret"), "[X]")],
            len('"[X]"') + 64,
        ),
    ],
)
def test_reply_payload_bytes(
    reply: dict, display_names: dict[str, str], masks: Masks, expected: int
):
    cost = reply_payload_bytes(
        reply, bot_user_id="U0BOT", display_names=display_names, masks=masks
    )

    assert cost == expected


A = _to_fetch("A", "image")
B = _to_fetch("B", "image")
C = _to_fetch("C", "video")
FETCHED = [A, B, C]
FILE_A = {"id": "A", "size": 1}
FILE_B = {"id": "B", "size": 10}
FILE_C = {"id": "C", "size": 100}
# One that is not to be fetched.
FILE_Z = {"id": "Z", "size": 7}


@pytest.mark.parametrize(
    ("reply", "expected"),
    [
        ({"files": [FILE_B, FILE_A]}, ["B", "A"]),
        # A deleted file, and one an event tells by its ID alone.
        (
            {"files": [{"id": "D", "mode": "tombstone"}, {"id": "E"}, FILE_A]},
            ["D", "E", "A"],
        ),
        # What names no file.
        ({"files": ["A", None, {}, {"id": 1}, {"size": 1}, FILE_A]}, ["A"]),
        ({"files": []}, []),
        ({"files": None}, []),
        ({"files": "nonsense"}, []),
        ({}, []),
    ],
)
def test_file_ids_of(reply: dict, expected: list[str]):
    assert _file_ids_of(reply) == expected


@pytest.mark.parametrize(
    ("replies", "expected"),
    [
        (
            [{"files": [FILE_A, FILE_B]}, {"files": [FILE_C]}],
            {"A": 1, "B": 10, "C": 100},
        ),
        ([{"files": [FILE_A]}, {"files": [FILE_A]}], {"A": 1}),
        # A deleted file, and one an event tells by its ID alone, name no size.
        ([{"files": [{"id": "D", "mode": "tombstone"}, {"id": "E"}]}], {}),
        ([{"files": [{"id": "A", "size": "1"}, FILE_B]}], {"B": 10}),
        ([{"files": ["A", None, {}, {"id": 1, "size": 1}, {"size": 1}]}], {}),
        ([{"files": None}, {"files": "nonsense"}, {}], {}),
        ([], {}),
    ],
)
def test_file_sizes_by_id(replies: list[dict], expected: dict[str, int]):
    assert _file_sizes_by_id(replies) == expected


@pytest.mark.parametrize(
    ("replies", "expected"),
    [
        # In the order the files came in.
        ([{"files": [FILE_C]}, {"files": [FILE_A]}], [A, C]),
        ([{"files": [FILE_A, FILE_Z]}, {"files": [FILE_A]}], [A]),
        ([{"text": "hi"}], []),
        ([], []),
    ],
)
def test_listed_in(replies: list[dict], expected: list[FileToFetch]):
    assert _listed_in(replies, FETCHED) == expected


@pytest.mark.parametrize(
    ("replies", "kept", "sizes", "expected"),
    [
        # With 10 bytes around each, A costs 14 and B 26.
        ([{"files": [FILE_A, FILE_B]}], [A, B], {"A": 1, "B": 10}, 40),
        # A file costs its bytes once for every reply listing it.
        (
            [{"files": [FILE_A]}, {"files": [FILE_B, FILE_A]}],
            [A, B],
            {"A": 1, "B": 10},
            54,
        ),
        # One that is not kept is not attached.
        ([{"files": [FILE_A, FILE_B]}], [B], {"A": 1, "B": 10}, 26),
        ([{"files": [FILE_A]}], [], {"A": 1}, 0),
        # One whose size is not known costs what goes around it.
        ([{"files": [FILE_A]}], [A], {}, 10),
        ([{"text": "hi"}], [A], {"A": 1}, 0),
        ([], [A], {"A": 1}, 0),
    ],
)
def test_attached_bytes(
    replies: list[dict], kept: list[FileToFetch], sizes: dict[str, int], expected: int
):
    assert _attached_bytes(replies, kept, sizes, 10) == expected


@pytest.mark.parametrize(
    ("replies", "kept", "slots", "expected"),
    [
        (
            [{"files": [FILE_A, FILE_B, FILE_C]}],
            [A, B, C],
            {"image": 2, "video": 1},
            set(),
        ),
        (
            [{"files": [FILE_A, FILE_B, FILE_C]}],
            [A, B, C],
            {"image": 1, "video": 1},
            {"image"},
        ),
        (
            [{"files": [FILE_A, FILE_B, FILE_C]}],
            [A, B, C],
            {"image": 2, "video": 0},
            {"video"},
        ),
        # A file that two replies carry is two blocks.
        ([{"files": [FILE_A]}, {"files": [FILE_A]}], [A], {"image": 1}, {"image"}),
        ([{"files": [FILE_A]}, {"files": [FILE_A]}], [A], {"image": 2}, set()),
        # A modality with no slots named has none.
        ([{"files": [FILE_A, FILE_C]}], [A, C], {}, {"image", "video"}),
        # What is not kept, or not listed, takes no slot.
        ([{"files": [FILE_A, FILE_B]}], [A], {"image": 1}, set()),
        ([{"files": [FILE_Z]}], [A], {}, set()),
        ([], [A], {}, set()),
    ],
)
def test_modalities_past_slots(
    replies: list[dict],
    kept: list[FileToFetch],
    slots: dict[Modality, int],
    expected: set[Modality],
):
    assert _modalities_past_slots(replies, kept, slots) == expected


@pytest.mark.parametrize(
    ("reply", "newer", "kept", "expected"),
    [
        ({"files": [FILE_A, FILE_B]}, [], [A, B, C], [A, C]),
        ({"files": [FILE_B, FILE_A]}, [], [A, B, C], [B, C]),
        # One that a newer reply lists too is passed over.
        ({"files": [FILE_A, FILE_B]}, [{"files": [FILE_B]}], [A, B, C], [B, C]),
        ({"files": [FILE_A]}, [{}, {"files": [FILE_A]}], [A, B, C], [A, B, C]),
        # And so is one that is gone already, or never was to be fetched.
        ({"files": [FILE_A, FILE_B]}, [], [A, C], [C]),
        ({"files": [FILE_A, FILE_Z]}, [], [A, B, C], [B, C]),
        ({"text": "hi"}, [], [A, B, C], [A, B, C]),
        ({"files": [FILE_A]}, [], [], []),
    ],
)
def test_without_last_file_of(
    reply: dict,
    newer: list[dict],
    kept: list[FileToFetch],
    expected: list[FileToFetch],
):
    assert _without_last_file_of(reply, newer, kept) == expected


@pytest.mark.parametrize(
    ("replies", "modalities", "expected"),
    [
        # The last file of a reply, and that of the oldest reply.
        ([{"files": [FILE_A, FILE_B]}], {"image"}, [A, C]),
        ([{"files": [FILE_B, FILE_A]}], {"image"}, [B, C]),
        ([{"files": [FILE_A]}, {"files": [FILE_B]}], {"image"}, [B, C]),
        # One that a newer reply lists too is passed over.
        ([{"files": [FILE_A]}, {"files": [FILE_A, FILE_B]}], {"image"}, [A, C]),
        ([{"files": [FILE_A]}, {"files": [FILE_A]}], {"image"}, [B, C]),
        # Only these modalities give one up.
        ([{"files": [FILE_C]}, {"files": [FILE_A]}], {"image"}, [B, C]),
        ([{"files": [FILE_A]}, {"files": [FILE_C]}], {"video"}, [A, B]),
        ([{"files": [FILE_C]}, {"files": [FILE_A]}], {"image", "video"}, [A, B]),
        # There is none of them.
        ([{"files": [FILE_A]}], {"video"}, [A, B, C]),
        ([], {"image"}, [A, B, C]),
    ],
)
def test_without_oldest_file_in(
    replies: list[dict], modalities: set[Modality], expected: list[FileToFetch]
):
    assert _without_oldest_file_in(replies, FETCHED, modalities) == expected


@pytest.mark.parametrize(
    ("replies", "slots", "expected"),
    [
        (
            [{"files": [FILE_A, FILE_B]}, {"files": [FILE_C]}],
            {"image": 2, "video": 1},
            [A, B, C],
        ),
        # The oldest go first, and no more of them than need to.
        ([{"files": [FILE_A]}, {"files": [FILE_B]}], {"image": 1}, [B, C]),
        ([{"files": [FILE_A, FILE_B]}], {"image": 1}, [A, C]),
        ([{"files": [FILE_A, FILE_B]}], {"image": 0}, [C]),
        # A file two replies carry takes two slots, or goes.
        ([{"files": [FILE_A]}, {"files": [FILE_A, FILE_B]}], {"image": 3}, [A, B, C]),
        ([{"files": [FILE_A]}, {"files": [FILE_A, FILE_B]}], {"image": 2}, [A, C]),
        ([{"files": [FILE_A]}, {"files": [FILE_A, FILE_B]}], {"image": 1}, [C]),
        # Each modality has slots of its own, and none when not named.
        (
            [{"files": [FILE_C]}, {"files": [FILE_A, FILE_B]}],
            {"image": 1, "video": 1},
            [A, C],
        ),
        ([{"files": [FILE_A, FILE_C]}], {"image": 1}, [A, B]),
        ([], {}, [A, B, C]),
    ],
)
def test_within_slots(
    replies: list[dict], slots: dict[Modality, int], expected: list[FileToFetch]
):
    assert _within_slots(replies, FETCHED, slots) == expected


WITH_AB = {"user": "U1", "files": [FILE_A, FILE_B]}
WITH_BA = {"user": "U1", "files": [FILE_B, FILE_A]}
WITH_A = {"user": "U1", "files": [FILE_A]}
WITH_C = {"user": "U1", "files": [FILE_C]}
WORDS = {"user": "U1"}
BOTS = {"user": "U_BOT", "files": [FILE_B]}
THREAD = [WITH_AB, WITH_C, WORDS]


@pytest.mark.parametrize(
    ("replies", "text_bytes", "files", "max_bytes", "expected"),
    [
        # With 10 bytes around each, A costs 14, B 26 and C 146. A message gives
        # up its files first, the last of them before the rest, and then goes.
        (THREAD, [50, 5, 500], [A, B, C], 741, (THREAD, [A, B, C])),
        (THREAD, [50, 5, 500], [A, B, C], 740, (THREAD, [A, C])),
        (THREAD, [50, 5, 500], [A, B, C], 714, (THREAD, [C])),
        (THREAD, [50, 5, 500], [A, B, C], 700, ([WITH_C, WORDS], [C])),
        (THREAD, [50, 5, 500], [A, B, C], 650, ([WITH_C, WORDS], [])),
        (THREAD, [50, 5, 500], [A, B, C], 504, ([WORDS], [])),
        # The last stays, even where that is too much, but not its files.
        (THREAD, [50, 5, 500], [A, B, C], 499, ([WORDS], [])),
        ([WITH_A], [50], [A], 0, ([WITH_A], [])),
        # A file that a newer message carries stays with that one.
        ([WITH_BA, WITH_A], [50, 5], [A, B], 109, ([WITH_BA, WITH_A], [A, B])),
        ([WITH_BA, WITH_A], [50, 5], [A, B], 108, ([WITH_BA, WITH_A], [A])),
        ([WITH_A, WITH_A], [50, 5], [A], 83, ([WITH_A, WITH_A], [A])),
        ([WITH_A, WITH_A], [50, 5], [A], 82, ([WITH_A], [A])),
        ([WITH_A, WITH_A], [50, 5], [A], 18, ([WITH_A], [])),
        # The bot's replies that would open the rest go too, with their files.
        ([WORDS, BOTS, WORDS], [50, 5, 500], [B], 581, ([WORDS, BOTS, WORDS], [B])),
        ([WORDS, BOTS, WORDS], [50, 5, 500], [B], 580, ([WORDS], [])),
        # But for the newest reply.
        ([WORDS, BOTS], [50, 5], [B], 80, ([BOTS], [B])),
    ],
)
def test_within_bytes(
    replies: list[dict],
    text_bytes: list[int],
    files: list[FileToFetch],
    max_bytes: int,
    expected: tuple[list[dict], list[FileToFetch]],
):
    kept = _within_bytes(
        replies,
        files,
        text_bytes=text_bytes,
        bot_user_id="U_BOT",
        file_overhead_bytes=10,
        max_payload_bytes=max_bytes,
    )

    assert kept == expected


NAMES: dict[str, str] = {}
ONE_IMAGE: dict[Modality, int] = {"image": 1}
OLD = {"user": "U0AAA", "text": "old"}
NEW = {"user": "U0AAA", "text": "new"}
OLD_WITH_A = {**OLD, "files": [FILE_A]}
NEW_WITH_B = {**NEW, "files": [FILE_B]}
LONG = {"user": "U0AAA", "text": "a" * 100}
SHORTEN = [(re.compile("a{100}"), "b")]


@pytest.mark.parametrize(
    ("replies", "files", "masks", "max_bytes", "expected"),
    [
        # With what goes around it, "@U0AAA: old" costs 77 bytes.
        ([OLD, NEW], [], (), 154, ([OLD, NEW], [])),
        ([OLD, NEW], [], (), 153, ([NEW], [])),
        # Masks are applied before what fits is told: "@U0AAA: b" costs 75.
        ([LONG, NEW], [], (), 152, ([NEW], [])),
        ([LONG, NEW], [], SHORTEN, 152, ([LONG, NEW], [])),
        ([LONG, NEW], [], SHORTEN, 151, ([NEW], [])),
        # Files go for their slots, however few bytes there are.
        ([OLD_WITH_A, NEW_WITH_B], [A, B], (), 9_999, ([OLD_WITH_A, NEW_WITH_B], [B])),
        # Then for their bytes, before any message.
        ([OLD_WITH_A, NEW], [A], (), 154, ([OLD_WITH_A, NEW], [])),
        # A conversation of no replies stays one.
        ([], [], (), 9_999, ([], [])),
        ([], [], (), 0, ([], [])),
        ([], [], (), -1, ([], [])),
    ],
)
def test_compact_to_payload_budget(
    replies: list[dict],
    files: list[FileToFetch],
    masks: Masks,
    max_bytes: int,
    expected: tuple[list[dict], list[FileToFetch]],
):
    kept = compact_to_payload_budget(
        replies,
        files,
        bot_user_id="U0BOT",
        display_names=NAMES,
        file_overhead_bytes=10,
        masks=masks,
        max_payload_bytes=max_bytes,
        max_slots_by_modality=ONE_IMAGE,
    )

    assert kept == expected


OLD_WITH_MOST = {**OLD, "files": [{"id": "A", "size": 22_499_700}]}
OLD_WITH_MORE = {**OLD, "files": [{"id": "A", "size": 22_499_701}]}
D1 = _to_fetch("D1", "document")
D2 = _to_fetch("D2", "document")
D3 = _to_fetch("D3", "document")
D4 = _to_fetch("D4", "document")
D5 = _to_fetch("D5", "document")
D6 = _to_fetch("D6", "document")
SIX_DOCUMENTS = {
    "user": "U0AAA",
    "files": [
        {"id": "D1", "size": 1},
        {"id": "D2", "size": 1},
        {"id": "D3", "size": 1},
        {"id": "D4", "size": 1},
        {"id": "D5", "size": 1},
        {"id": "D6", "size": 1},
    ],
}


@pytest.mark.parametrize(
    ("replies", "files", "expected"),
    [
        # 30,000,000 bytes fit: 77 of text, 320 around the file, and its base64.
        ([OLD_WITH_MOST], [A], ([OLD_WITH_MOST], [A])),
        ([OLD_WITH_MORE], [A], ([OLD_WITH_MORE], [])),
        # Converse takes five documents, and the last attached goes first.
        (
            [SIX_DOCUMENTS],
            [D1, D2, D3, D4, D5, D6],
            ([SIX_DOCUMENTS], [D1, D2, D3, D4, D5]),
        ),
    ],
)
def test_compact_to_payload_budget_without_limits_given(
    replies: list[dict],
    files: list[FileToFetch],
    expected: tuple[list[dict], list[FileToFetch]],
):
    kept = compact_to_payload_budget(
        replies,
        files,
        bot_user_id="U0BOT",
        display_names=NAMES,
        file_overhead_bytes=320,
    )

    assert kept == expected
