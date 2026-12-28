from __future__ import annotations

from base64 import b64encode
from collections.abc import Callable
from copy import deepcopy
from dataclasses import replace
from itertools import permutations, product

from cobito._files_logic import FileToFetch, Modality
from cobito._payload_logic import (
    MAX_PAYLOAD_BYTES,
    _attached_bytes,
    _file_ids_of,
    _file_sizes_by_id,
    _modalities_past_slots,
    _without_last_file_of,
    _without_oldest_file_in,
    compact_to_payload_budget,
    file_payload_bytes,
    reply_payload_bytes,
)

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
    rewrite: Callable[[str], str] | None = None,
) -> int:
    return reply_payload_bytes(
        reply,
        bot_user_id="UBOT",
        display_names=display_names or {},
        rewrite=rewrite,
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
        # And what a rewrite makes of it is what counts.
        assert _cost(_reply("UBOT", "secret"), rewrite=lambda _, t=text: t) == cost


# --- compaction --------------------------------------------------------------


def test_a_rewrite_is_applied_before_what_fits_is_told():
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
                    rewrite=rewrite,
                    max_payload_bytes=budget,
                )[0]
                for given, rewrite in (
                    (replies, lambda text: text.replace(long, short)),
                    (rewritten, None),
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


def test_file_entries_that_name_no_file_count_for_nothing():
    file = {"id": "F1", "size": 3_000}
    malformed: list[object] = ["nonsense", None, ["nope"], [{"size": 5}, 3]]
    for odd, budget in product(malformed, (1, 200, 300, 2_500, 4_400, 9_000)):
        for with_file in (False, True) if isinstance(odd, list) else (False,):
            shown = [file] if with_file else []
            selections = [_selection("F1")] if with_file else []
            kept = [
                compact_to_payload_budget(
                    [
                        {"user": "U0AAA", "text": "old", "files": files},
                        _reply("U0AAA", "new"),
                    ],
                    selections,
                    bot_user_id="UBOT",
                    display_names={},
                    file_overhead_bytes=OVERHEAD,
                    max_payload_bytes=budget,
                )
                for files in ([*odd, *shown] if isinstance(odd, list) else odd, shown)
            ]
            assert [r["text"] for r in kept[0][0]] == [r["text"] for r in kept[1][0]]
            assert kept[0][1] == kept[1][1]


def test_the_thread_that_survives_fits_and_is_cut_only_from_the_oldest_end():
    # Every reply attaches files of its own: a file ID is not shared between
    # messages here. Sizes and budgets straddle a file, a reply, and both.
    users = ("U0AAA", "UBOT")
    texts = ("", "ああ")
    attachments = ((), (3_000,), (10, 3_000), (3_000, 1))
    budgets = (1, 200, 300, 2_500, 4_400, 5_000, 9_000, 20_000)
    for count in range(1, 4):
        for shapes in product(product(users, texts, attachments), repeat=count):
            replies = [
                _reply(
                    user,
                    text,
                    [(f"F{index}_{n}", size) for n, size in enumerate(sizes)],
                )
                for index, (user, text, sizes) in enumerate(shapes)
            ]
            sizes_by_id = {
                file["id"]: file["size"]
                for reply in replies
                for file in reply.get("files", [])
            }
            # Newest first, the way the selection hands them over; the bot's
            # own uploads are not taken.
            selections = [
                _selection(file["id"])
                for reply in reversed(replies)
                if reply["user"] != "UBOT"
                for file in reply.get("files", [])
            ]
            for budget in budgets:
                before = deepcopy((replies, selections))
                kept_replies, kept_files = compact_to_payload_budget(
                    replies,
                    selections,
                    bot_user_id="UBOT",
                    display_names={},
                    file_overhead_bytes=OVERHEAD,
                    max_payload_bytes=budget,
                )
                assert (replies, selections) == before
                case = (shapes, budget)

                # A non-empty suffix of the thread, and a subsequence of the
                # selection.
                assert kept_replies == replies[len(replies) - len(kept_replies) :]
                assert kept_replies, case
                remaining = iter(selections)
                assert all(kept in remaining for kept in kept_files), case

                # What went is the dropped replies' files and the oldest kept
                # reply's last ones, so that reply keeps a prefix of its own.
                dropped_ids = {s.file_id for s in selections} - {
                    s.file_id for s in kept_files
                }
                oldest_ids = [f["id"] for f in kept_replies[0].get("files", [])]
                newer_ids = {
                    f["id"]
                    for reply in kept_replies[1:]
                    for f in reply.get("files", [])
                }
                assert not dropped_ids & newer_ids, case
                kept_ids = {s.file_id for s in kept_files}
                kept_of_oldest = [i for i in oldest_ids if i in kept_ids]
                selected_of_oldest = [
                    i for i in oldest_ids if i in {s.file_id for s in selections}
                ]
                assert kept_of_oldest == selected_of_oldest[: len(kept_of_oldest)]

                # What is kept fits, unless it is down to the last reply alone.
                estimate = sum(
                    reply_payload_bytes(r, bot_user_id="UBOT", display_names={})
                    for r in kept_replies
                ) + sum(_file_bytes(sizes_by_id[s.file_id]) for s in kept_files)
                if len(kept_replies) > 1 or kept_files:
                    assert estimate <= budget, case

                # Nothing went that the budget had room for: putting back
                # the last thing dropped would not have fitted.
                if len(selected_of_oldest) > len(kept_of_oldest):
                    restored = selected_of_oldest[len(kept_of_oldest)]
                    assert estimate + _file_bytes(sizes_by_id[restored]) > budget
                elif len(kept_replies) < len(replies):
                    # The bot's replies go along with the person's before them.
                    dropped = replies[: len(replies) - len(kept_replies)]
                    people = [i for i, r in enumerate(dropped) if r["user"] != "UBOT"]
                    restored_replies = dropped[people[-1] if people else 0 :]
                    assert (
                        estimate
                        + sum(
                            reply_payload_bytes(r, bot_user_id="UBOT", display_names={})
                            for r in restored_replies
                        )
                        > budget
                    ), case
                    assert kept_replies[0]["user"] != "UBOT" or len(kept_replies) == 1


def test_a_file_several_replies_carry_is_counted_once_per_reply():
    # A downloaded file goes into every message that lists it. The selection
    # holds it once per reply when slots allow, or only once when the
    # modality's slots run out.
    shared = ("S", 2_000)
    attachments = ((), (shared,), (("A", 10), shared), (shared, ("A", 10)))
    budgets = (1, 300, 2_500, 4_400, 5_000, 7_000, 9_000, 20_000)
    for count in range(1, 4):
        for shapes in product(attachments, repeat=count):
            replies = [
                _reply(
                    "U0AAA",
                    f"r{index}",
                    [
                        (file_id if file_id == "S" else f"{file_id}{index}", size)
                        for file_id, size in files
                    ],
                )
                for index, files in enumerate(shapes)
            ]
            sizes_by_id = {
                file["id"]: file["size"]
                for reply in replies
                for file in reply.get("files", [])
            }
            per_reply = [
                _selection(file["id"])
                for reply in reversed(replies)
                for file in reply.get("files", [])
            ]
            once = list({s.file_id: s for s in reversed(per_reply)}.values())[::-1]
            for selections, budget in product((per_reply, once), budgets):
                before = deepcopy((replies, selections))
                kept_replies, kept_files = compact_to_payload_budget(
                    replies,
                    selections,
                    bot_user_id="UBOT",
                    display_names={},
                    file_overhead_bytes=OVERHEAD,
                    max_payload_bytes=budget,
                )
                assert (replies, selections) == before
                case = (shapes, [s.file_id for s in selections], budget)

                assert kept_replies, case
                assert kept_replies == replies[len(replies) - len(kept_replies) :]

                # A file a kept newer reply carries is still there.
                kept_ids = {s.file_id for s in kept_files}
                newer_ids = {
                    f["id"]
                    for reply in kept_replies[1:]
                    for f in reply.get("files", [])
                }
                selected_ids = {s.file_id for s in selections}
                assert newer_ids & selected_ids <= kept_ids, case

                # What is kept fits, counting a file once per reply that
                # carries it, unless it is down to the last reply alone.
                estimate = sum(
                    reply_payload_bytes(r, bot_user_id="UBOT", display_names={})
                    for r in kept_replies
                ) + sum(
                    _file_bytes(sizes_by_id[f["id"]])
                    for r in kept_replies
                    for f in r.get("files", [])
                    if f["id"] in kept_ids
                )
                if len(kept_replies) > 1 or kept_files:
                    assert estimate <= budget, case


def _blocks(shapes: tuple, files: list[FileToFetch], modality: str) -> int:
    """Count the blocks of a modality, one per reply that lists the file."""
    ids = {f.file_id for f in files if f.modality == modality}
    return sum(file_id in ids for listed in shapes for file_id in listed)


def test_files_go_until_each_modality_fits_its_slots_and_no_message_does():
    # Two documents, an image and a video, each of which any reply may list;
    # an ID two replies list is one file attached to both. The budget holds
    # everything, so only the counts can make anything go.
    modalities: dict[str, Modality] = {
        "D1": "document",
        "D2": "document",
        "I1": "image",
        "V1": "video",
    }
    listings = [
        list(ids) for count in range(3) for ids in permutations(modalities, count)
    ]
    slot_sets: tuple[dict[Modality, int], ...] = (
        {"document": 1, "image": 1, "video": 1},
        {"document": 2, "image": 0},
    )
    for count in range(1, 4):
        for shapes in product(listings, repeat=count):
            replies = [
                _reply("U0AAA", f"r{index}", [(file_id, 10) for file_id in ids])
                for index, ids in enumerate(shapes)
            ]
            listed = list(
                dict.fromkeys(file_id for ids in reversed(shapes) for file_id in ids)
            )
            selections = [
                FileToFetch(
                    file_id=file_id,
                    url=f"https://files.slack.com/{file_id}",
                    modality=modalities[file_id],
                    format="pdf",
                    name=file_id,
                    editable=False,
                )
                for file_id in listed
            ]
            for slots in slot_sets:
                before = deepcopy((replies, selections))

                kept_replies, kept_files = compact_to_payload_budget(
                    replies,
                    selections,
                    bot_user_id="UBOT",
                    display_names={},
                    file_overhead_bytes=OVERHEAD,
                    max_slots_by_modality=slots,
                )

                assert (replies, selections) == before
                case = (shapes, slots)
                assert kept_replies == replies, case
                remaining = iter(selections)
                assert all(kept in remaining for kept in kept_files), case

                # The order files go in: the oldest message first, and its
                # last attachment first, a file belonging to the newest
                # message that lists it.
                home = {
                    file_id: (index, -position)
                    for index, ids in enumerate(shapes)
                    for position, file_id in enumerate(ids)
                }
                for modality in ("document", "image", "video"):
                    limit = slots.get(modality, 0)
                    assert _blocks(shapes, kept_files, modality) <= limit, case
                    of_modality = sorted(
                        (s for s in selections if s.modality == modality),
                        key=lambda s: home[s.file_id],
                    )
                    gone = [s for s in of_modality if s not in kept_files]
                    # What went is where that order starts, and no more than
                    # had to: putting back the last of it would not fit.
                    assert gone == of_modality[: len(gone)], case
                    if gone:
                        restored = [*kept_files, gone[-1]]
                        assert _blocks(shapes, restored, modality) > limit, case


# --- the parts of the cut, each on its own ----------------------------------------

MODALITY: dict[str, Modality] = {"A": "image", "B": "image", "C": "video"}
KEPT = [replace(_selection(name), modality=MODALITY[name]) for name in "ABC"]
SIZES = {"A": 1, "B": 10, "C": 100}


def _listings(most: int) -> list[tuple[str, ...]]:
    """What the files of so many replies can be."""
    each = ["", "A", "AB", "BA", "C", "AC", "ZA"]
    return [names for count in range(most + 1) for names in product(each, repeat=count)]


def _listing(names: str) -> dict:
    return _reply("U1", files=[(name, SIZES.get(name, 7)) for name in names])


def test_only_what_slack_names_as_a_file_is_one():
    others: list[object] = ["A", None, {}, {"id": 1, "size": 1}, {"size": 1}]
    for names in ("", "A", "BA", "ABC"):
        reply = _listing(names)
        for files in ([*others, *reply["files"]], [*reply["files"], *others]):
            assert _file_ids_of({"files": files}) == list(names)
            assert _file_sizes_by_id([{"files": files}]) == {
                name: SIZES[name] for name in names
            }
    for reply in ({}, {"files": None}):
        assert _file_ids_of(reply) == []
        assert _file_sizes_by_id([reply]) == {}
    assert _file_sizes_by_id([{"files": [{"id": "A", "size": "1"}]}]) == {}


def test_files_cost_their_bytes_once_for_every_reply_listing_them():
    for names in _listings(3):
        replies = [_listing(each) for each in names]
        for kept in (KEPT, KEPT[:1], []):
            ids = [selection.file_id for selection in kept]
            cost = _attached_bytes(replies, kept, SIZES, OVERHEAD)
            assert cost == sum(
                "".join(names).count(name) * _file_bytes(SIZES[name]) for name in ids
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
                continue
            dropped = _dropped(KEPT, _without_oldest_file_in(replies, KEPT, modalities))

            assert dropped in ours
            # The newest listing of the one that goes is older than, or in the
            # same reply as, that of every other.
            newest = {
                name: max(at for at, each in enumerate(names) if name in each)
                for name in ours
            }
            assert newest[str(dropped)] == min(newest.values())
