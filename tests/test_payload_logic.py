from __future__ import annotations

from copy import deepcopy
from itertools import permutations, product

from cobito._files_logic import FileToFetch, Modality
from cobito._payload_logic import (
    MAX_PAYLOAD_BYTES,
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


def _compact(replies: list[dict], file_ids: list[str], budget: int):
    kept_replies, kept_files = compact_to_payload_budget(
        replies,
        [_selection(f) for f in file_ids],
        bot_user_id="UBOT",
        display_names={},
        file_overhead_bytes=OVERHEAD,
        max_payload_bytes=budget,
    )
    return [r["text"] for r in kept_replies], [f.file_id for f in kept_files]


# --- estimates ---------------------------------------------------------------


def test_a_file_costs_its_base64_and_the_overhead():
    for size, encoded in [(0, 0), (1, 4), (2, 4), (3, 4), (4, 8), (3_000, 4_000)]:
        assert file_payload_bytes(size, overhead_bytes=7) == encoded + 7


def test_a_reply_costs_its_text_as_json_and_the_message_overhead():
    plain = reply_payload_bytes(
        _reply("U0AAA", "hi"), bot_user_id="UBOT", display_names={}
    )
    named = reply_payload_bytes(
        _reply("U0AAA", "hi"), bot_user_id="UBOT", display_names={"U0AAA": "iwamot"}
    )
    japanese = reply_payload_bytes(
        _reply("U0AAA", "ああ"), bot_user_id="UBOT", display_names={}
    )

    # "@U0AAA: hi" and "@iwamot: hi" differ by one character; "ああ" escapes
    # to twelve ASCII bytes where "hi" is two.
    assert named - plain == 1
    assert japanese - plain == 10


def test_rewrite_is_counted_as_it_is_sent():
    reply = _reply("U0AAA", "secret")
    plain = reply_payload_bytes(reply, bot_user_id="UBOT", display_names={})
    masked = reply_payload_bytes(
        reply, bot_user_id="UBOT", display_names={}, rewrite=lambda _: "x"
    )

    assert plain - masked == len("secret") - len("x")


def test_rewrite_is_applied_when_compacting():
    replies = [_reply("U0AAA", "a" * 100), _reply("U0AAA", "new")]
    budget = reply_payload_bytes(
        replies[0], bot_user_id="UBOT", display_names={}, rewrite=lambda _: ""
    ) + reply_payload_bytes(replies[1], bot_user_id="UBOT", display_names={})

    kept, _ = compact_to_payload_budget(
        replies,
        [],
        bot_user_id="UBOT",
        display_names={},
        file_overhead_bytes=OVERHEAD,
        rewrite=lambda text: text.replace("a" * 100, ""),
        max_payload_bytes=budget,
    )

    assert kept == replies


def test_the_default_ceiling_is_max_payload_bytes():
    replies = [_reply("U0AAA", "old", [("F1", 10)]), _reply("U0AAA", "new")]

    assert compact_to_payload_budget(
        replies,
        [_selection("F1")],
        bot_user_id="UBOT",
        display_names={},
        file_overhead_bytes=OVERHEAD,
    ) == (replies, [_selection("F1")])
    assert MAX_PAYLOAD_BYTES == 30_000_000


# --- compaction --------------------------------------------------------------


def test_nothing_is_dropped_when_it_already_fits():
    replies = [_reply("U0AAA", "old", [("F1", 10)]), _reply("U0AAA", "new")]

    assert _compact(replies, ["F1"], MAX_PAYLOAD_BYTES) == (["old", "new"], ["F1"])


def test_the_bots_replies_go_with_what_they_answered():
    replies = [
        _reply("U0AAA", "x" * 1_000),
        _reply("UBOT", "answer"),
        _reply("U0AAA", "new"),
    ]

    assert _compact(replies, [], 1_000) == (["new"], [])


def test_the_last_attachment_goes_before_any_message():
    replies = [
        _reply("U0AAA", "old", [("F1", 3_000_000), ("F2", 3_000_000)]),
        _reply("U0AAA", "new"),
    ]

    # Room for one of the two files, and both texts. The one attached first
    # is the one kept.
    budget = _file_bytes(3_000_000) + 1_000

    assert _compact(replies, ["F1", "F2"], budget) == (["old", "new"], ["F1"])


def test_a_message_goes_only_once_its_own_attachments_are_gone():
    replies = [
        _reply("U0AAA", "old", [("F1", 3_000_000)]),
        _reply("U0AAA", "mid", [("F2", 3_000_000)]),
        _reply("U0AAA", "new"),
    ]

    # Room for one file and two texts: the oldest message gives up its file,
    # and then, still one text too many, gives up itself.
    budget = (
        _file_bytes(3_000_000)
        + reply_payload_bytes(replies[1], bot_user_id="UBOT", display_names={})
        + reply_payload_bytes(replies[2], bot_user_id="UBOT", display_names={})
    )

    assert _compact(replies, ["F1", "F2"], budget) == (["mid", "new"], ["F2"])


def test_an_older_message_is_emptied_before_a_newer_one_is_touched():
    replies = [
        _reply("U0AAA", "old", [("F1", 3_000_000)]),
        _reply("U0AAA", "new", [("F2", 3_000_000)]),
    ]

    # Only the text fits, so both files go — the older one first.
    budget = 1_000

    kept_texts, kept_files = _compact(replies, ["F1", "F2"], budget)

    assert kept_files == []
    assert kept_texts == ["new"]


def test_the_last_reply_survives_even_when_it_does_not_fit():
    replies = [_reply("U0AAA", "the question", [("F1", 3_000_000)])]

    kept_texts, kept_files = _compact(replies, ["F1"], 1)

    assert kept_texts == ["the question"]
    assert kept_files == []


def test_both_files_of_the_oldest_message_go_before_the_message_does():
    replies = [
        _reply("U0AAA", "old", [("F1", 10), ("F2", 10)]),
        _reply("U0AAA", "new"),
    ]

    # Only the newest text fits, so both of the older message's files go
    # first, and the message itself follows.
    budget = reply_payload_bytes(replies[1], bot_user_id="UBOT", display_names={})

    assert _compact(replies, ["F1", "F2"], budget) == (["new"], [])


def test_a_reply_whose_files_key_is_not_a_list_has_nothing_to_give_up():
    replies = [
        {"user": "U0AAA", "text": "old", "files": "nonsense"},
        _reply("U0AAA", "new"),
    ]

    # With no attachment to drop, the reply itself is what goes.
    budget = reply_payload_bytes(replies[1], bot_user_id="UBOT", display_names={})

    assert _compact(replies, [], budget) == (["new"], [])


def test_malformed_file_entries_do_not_break_the_walk():
    replies = [
        {"user": "U0AAA", "text": "old", "files": ["nope", {"size": 5}, {"id": "F1"}]},
        _reply("U0AAA", "new"),
    ]

    budget = reply_payload_bytes(replies[1], bot_user_id="UBOT", display_names={})

    assert _compact(replies, ["F1"], budget) == (["new"], [])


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
