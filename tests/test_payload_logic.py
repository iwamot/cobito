from __future__ import annotations

import re
from base64 import b64encode
from copy import deepcopy
from dataclasses import replace
from itertools import product

from cobito._files_logic import FileToFetch, Modality
from cobito._payload_logic import (
    MAX_PAYLOAD_BYTES,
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
from cobito._replies_logic import Masks, start_on_a_person

OVERHEAD = 320


def _file_bytes(size: int) -> int:
    return file_payload_bytes(size, overhead_bytes=OVERHEAD)


def _reply(
    user: str, text: str = "", files: list[tuple[str, int]] | None = None
) -> dict:
    reply: dict = {"user": user, "text": text}
    if files is not None:
        reply["files"] = [{"id": file_id, "size": size} for file_id, size in files]
    return reply


def _selection(file_id: str) -> FileToFetch:
    return FileToFetch(
        file_id=file_id,
        url=f"https://files.slack.com/{file_id}",
        modality="image",
        format="png",
        name=f"{file_id}.png",
        editable=False,
    )


# --- estimates ---------------------------------------------------------------


def test_a_file_costs_its_base64_and_the_overhead():
    for size, overhead in product(range(200), (0, 7, OVERHEAD)):
        encoded = len(b64encode(b"x" * size))
        assert file_payload_bytes(size, overhead_bytes=overhead) == encoded + overhead


def _cost(
    reply: dict,
    display_names: dict[str, str] | None = None,
    masks: Masks = (),
) -> int:
    return reply_payload_bytes(
        reply,
        bot_user_id="UBOT",
        display_names=display_names or {},
        masks=masks,
    )


# What each character is sent as by `json.dumps`.
COSTS = {"a": 1, "/": 1, '"': 2, "\\": 2, "\n": 2, "あ": 6, "😀": 12}


def test_a_reply_costs_what_is_sent_of_it_as_json_and_an_overhead():
    overhead = _cost(_reply("UBOT", ""))
    # Room for the role and the lists around the text, in either request shape.
    assert overhead >= len('""') + 57
    for characters in product(COSTS, repeat=3):
        # Whitespace at an end is not part of what a reply says.
        text = f"a{''.join(characters)}a"
        cost = overhead + 2 + sum(COSTS[character] for character in characters)

        assert _cost(_reply("UBOT", text)) == cost
        # A person's goes behind their name, or their ID without one.
        assert _cost(_reply("U0AAA", text)) == cost + len("@U0AAA: ")
        assert (
            _cost(_reply("U0AAA", text), display_names={"U0AAA": "岩"})
            == cost + len("@: ") + 6
        )
        # And what stands in for a masked word is what counts.
        masks = [(re.compile("secret"), text)]
        assert _cost(_reply("UBOT", "secret"), masks=masks) == cost


# --- compaction --------------------------------------------------------------


def test_masks_are_applied_before_what_fits_is_told():
    long, short = "a" * 100, "b"
    for texts in product((long, short), repeat=3):
        replies = [_reply("U0AAA", text) for text in texts]
        rewritten = [_reply("U0AAA", text.replace(long, short)) for text in texts]
        for budget in range(60, 700, 20):
            kept = [
                compact_to_payload_budget(
                    given,
                    [],
                    bot_user_id="UBOT",
                    display_names={},
                    file_overhead_bytes=OVERHEAD,
                    masks=masks,
                    max_payload_bytes=budget,
                )[0]
                for given, masks in (
                    (replies, [(re.compile(long), short)]),
                    (rewritten, []),
                )
            ]
            assert len(kept[0]) == len(kept[1]), (texts, budget)


def test_without_a_budget_given_thirty_million_bytes_fit_and_no_more():
    assert MAX_PAYLOAD_BYTES == 30_000_000
    texts = sum(_cost(_reply("U0AAA", text)) for text in ("old", "new"))
    room = MAX_PAYLOAD_BYTES - texts - OVERHEAD
    largest = room // 4 * 3
    for size, fits in ((largest, True), (largest + 1, False)):
        replies = [_reply("U0AAA", "old", [("F1", size)]), _reply("U0AAA", "new")]
        assert compact_to_payload_budget(
            replies,
            [_selection("F1")],
            bot_user_id="UBOT",
            display_names={},
            file_overhead_bytes=OVERHEAD,
        ) == (replies, [_selection("F1")] if fits else [])


def test_without_slots_given_five_documents_stay():
    files = [
        replace(_selection(f"D{n}"), modality="document", format="pdf")
        for n in range(6)
    ]
    replies = [_reply("U0AAA", files=[(file.file_id, 1) for file in files])]
    # Converse takes five documents, and the last attached is the first to go.
    assert compact_to_payload_budget(
        replies,
        files,
        bot_user_id="UBOT",
        display_names={},
        file_overhead_bytes=OVERHEAD,
    ) == (replies, files[:5])


def test_a_conversation_of_no_replies_stays_one_whatever_the_ceiling():
    for budget in (-1, 0, 10**9):
        kept, _ = compact_to_payload_budget(
            [],
            [_selection("A")],
            bot_user_id="UBOT",
            display_names={},
            file_overhead_bytes=OVERHEAD,
            max_payload_bytes=budget,
        )
        assert kept == []


# --- the parts of the cut, each on its own ----------------------------------------

MODALITY: dict[str, Modality] = {"A": "image", "B": "image", "C": "video"}
KEPT = [replace(_selection(name), modality=MODALITY[name]) for name in "ABC"]
SIZES = {"A": 1, "B": 10, "C": 100}


BOT = "UBOT"


def _listings(most: int) -> list[tuple[str, ...]]:
    """What the files of so many replies can be."""
    each = ["", "A", "AB", "BA", "C", "AC", "ZA"]
    return [names for count in range(most + 1) for names in product(each, repeat=count)]


def _listing(names: str) -> dict:
    return _reply("U1", files=[(name, SIZES.get(name, 7)) for name in names])


def test_a_replys_files_are_read_in_order_with_the_sizes_slack_names():
    # A deleted file, and one an event tells by its ID alone, name no size.
    unsized = [{"id": "D", "mode": "tombstone"}, {"id": "E", "mode": "file_access"}]
    odd: list[object] = ["A", None, {}, {"id": 1, "size": 1}, {"size": 1}]
    for names in ("", "A", "BA", "ABC"):
        reply = _listing(names)
        sizes = {name: SIZES[name] for name in names}
        assert _file_ids_of(reply) == list(names)
        assert _file_sizes_by_id([reply]) == sizes
        more = {"files": [*reply["files"], *unsized]}
        assert _file_ids_of(more) == [*names, "D", "E"]
        assert _file_sizes_by_id([more, reply]) == sizes
        # What names no file counts for nothing.
        for files in ([*odd, *reply["files"]], [*reply["files"], *odd]):
            assert _file_ids_of({"files": files}) == list(names)
            assert _file_sizes_by_id([{"files": files}]) == sizes
    assert _file_sizes_by_id([{"files": [{"id": "A", "size": "1"}]}]) == {}
    for reply in ({}, {"files": None}, {"files": "nonsense"}):
        assert _file_ids_of(reply) == []
        assert _file_sizes_by_id([reply]) == {}


def test_a_file_stays_while_any_reply_lists_it():
    for names in _listings(2):
        listed = "".join(names)
        kept = _listed_in([_listing(each) for each in names], KEPT)
        assert kept == [KEPT["ABC".index(name)] for name in "ABC" if name in listed]


def test_files_cost_their_bytes_once_for_every_reply_listing_them():
    for names in _listings(3):
        replies = [_listing(each) for each in names]
        for kept in (KEPT, KEPT[:1], []):
            ids = [selection.file_id for selection in kept]
            cost = _attached_bytes(replies, kept, SIZES, OVERHEAD)
            assert cost == sum(
                "".join(names).count(name) * _file_bytes(SIZES[name]) for name in ids
            )
            # One whose size is not known costs what goes around it.
            assert _attached_bytes(replies, kept, {}, OVERHEAD) == sum(
                "".join(names).count(name) * OVERHEAD for name in ids
            )


def test_a_modality_is_past_its_slots_when_its_listings_are():
    for names in _listings(3):
        replies = [_listing(each) for each in names]
        listed = "".join(names)
        images = listed.count("A") + listed.count("B")
        for image, video in product(range(4), repeat=2):
            past = _modalities_past_slots(
                replies, KEPT, {"image": image, "video": video}
            )
            assert ("image" in past) is (images > image)
            assert ("video" in past) is (listed.count("C") > video)
        # A modality with no slots named has none.
        assert _modalities_past_slots(replies, KEPT, {}) == {
            MODALITY[name] for name in listed if name in MODALITY
        }
        assert _modalities_past_slots(replies, [], {}) == set()


def _dropped(before: list[FileToFetch], after: list[FileToFetch]) -> str | None:
    """The one file that is gone, the rest being as they were."""
    gone = [selection.file_id for selection in before if selection not in after]
    assert [each for each in before if each.file_id not in gone] == after
    assert len(gone) <= 1
    return gone[0] if gone else None


def test_the_last_file_of_a_reply_goes_unless_a_newer_one_lists_it():
    for first, *newer in _listings(3)[1:]:
        rest = [_listing(each) for each in newer]
        for kept in (KEPT, KEPT[:1], []):
            dropped = _dropped(kept, _without_last_file_of(_listing(first), rest, kept))

            own = [
                name
                for name in first
                if name in {selection.file_id for selection in kept}
                and name not in "".join(newer)
            ]
            assert dropped == (own[-1] if own else None)


def test_the_oldest_file_of_a_modality_goes_that_no_newer_reply_lists():
    every: list[set[Modality]] = [{"image"}, {"video"}, {"image", "video"}]
    for names in _listings(3):
        replies = [_listing(each) for each in names]
        listed = "".join(names)
        for modalities in every:
            ours = [name for name in listed if MODALITY.get(name) in modalities]
            if not ours:
                assert _without_oldest_file_in(replies, KEPT, modalities) == KEPT
                continue
            dropped = _dropped(KEPT, _without_oldest_file_in(replies, KEPT, modalities))

            assert dropped in ours
            # Of the files its message shows, it is the last that may go.
            home = max(at for at, each in enumerate(names) if str(dropped) in each)
            alone = [
                n
                for n in names[home]
                if n in ours and n not in "".join(names[home + 1 :])
            ]
            assert dropped == alone[-1]
            # The newest listing of the one that goes is older than, or in the
            # same reply as, that of every other.
            newest = {
                name: max(at for at, each in enumerate(names) if name in each)
                for name in ours
            }
            assert newest[str(dropped)] == min(newest.values())


def test_files_go_until_every_modality_fits_its_slots_and_no_more_than_that():
    for listings in _listings(3):
        replies = [_listing(names) for names in listings]
        # The order files go in: the oldest message first, and its last file
        # first, a file being of the newest message that lists it.
        home = {
            name: (at, -names.index(name))
            for at, names in enumerate(listings)
            for name in names
        }
        for image, video in product(range(3), repeat=2):
            slots: dict[Modality, int] = {"image": image, "video": video}
            kept = _within_slots(replies, KEPT, slots)
            case = (listings, slots)

            assert not _modalities_past_slots(replies, kept, slots), case
            assert [file for file in KEPT if file in kept] == kept, case
            for modality in slots:
                files = [f for f in KEPT if f.modality == modality]
                order = sorted(
                    (f for f in files if f.file_id in home),
                    key=lambda f: home[f.file_id],
                )
                gone = [f for f in files if f not in kept]
                assert gone == sorted(order[: len(gone)], key=KEPT.index), case
                if gone:
                    # The last to go had no room.
                    restored = [*kept, order[len(gone) - 1]]
                    past = _modalities_past_slots(replies, restored, slots)
                    assert modality in past, case


def _cost_of(kept: list[dict], files: list[FileToFetch], texts: list[int]) -> int:
    """What the newest replies cost with these files, 10 bytes added to each."""
    text = sum(texts[len(texts) - len(kept) :])
    return text + _attached_bytes(kept, files, {**SIZES, "Z": 7}, 10)


def test_what_goes_for_its_bytes_goes_one_by_one_from_the_oldest_end():
    for listings, authors in product(_listings(3)[1:], product((BOT, "U1"), repeat=3)):
        replies = [
            {**_listing(names), "user": author}
            for names, author in zip(listings, authors, strict=False)
        ]
        texts = [50, 5, 500][: len(replies)]
        before = deepcopy(replies)

        def within(
            most: int, replies: list[dict] = replies, texts: list[int] = texts
        ) -> tuple[list[dict], list[FileToFetch]]:
            return _within_bytes(
                replies,
                KEPT,
                text_bytes=texts,
                bot_user_id=BOT,
                file_overhead_bytes=10,
                max_payload_bytes=most,
            )

        kept, files = replies, KEPT
        # What fits is left as it is; a byte less, and the next thing goes.
        while within(cost := _cost_of(kept, files, texts)) == (kept, files):
            fewer, left = within(cost - 1)
            if (fewer, left) == (kept, files):
                break
            case = (listings, authors, len(kept))
            newer = {name for reply in kept[1:] for name in _file_ids_of(reply)}
            own = [
                name
                for name in _file_ids_of(kept[0])
                if name in {f.file_id for f in files} and name not in newer
            ]
            if own:
                # A message gives up its files first, the last of them before
                # the rest, but for one that a newer message shows too.
                assert fewer == kept, case
                assert left == [f for f in files if f.file_id != own[-1]], case
            else:
                # Then it goes, with the bot's replies that would open the rest.
                assert fewer == start_on_a_person(kept[1:], bot_user_id=BOT), case
                listed = {name for reply in fewer for name in _file_ids_of(reply)}
                assert left == [f for f in files if f.file_id in listed], case
            kept, files = fewer, left
        # The last reply stays, without its files, even where that is too much.
        assert kept == replies[-1:], (listings, authors)
        assert not {f.file_id for f in files} & set(_file_ids_of(kept[0]))
        assert replies == before
