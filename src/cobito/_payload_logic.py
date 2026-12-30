"""Pure logic for cutting a thread down to what one request payload holds.

`select_files` decides which files are eligible at all; this module
decides which of them, and which replies, survive once the whole payload has
to fit, and once each modality's blocks are counted the way they will be
attached. It works from Slack's metadata rather than the files themselves,
so what it discards is never downloaded.
"""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Mapping

from cobito._fields_logic import files_of, text_in
from cobito._files_logic import MAX_SLOTS_BY_MODALITY, FileToFetch, Modality
from cobito._replies_logic import Masks, build_reply_text, start_on_a_person

# How large one request payload may grow. Bedrock Converse refuses a request
# whose whole body passes 32,000,000 bytes (measured 2026-08-26, the same
# boundary on nova-lite and claude-haiku-4-5). The 2,000,000 between that and
# this also holds what is not counted here — a system prompt, tool
# definitions — and closing it would win nothing: a thread carrying this much
# already takes long enough to transfer that the last two megabytes make no
# odds, and a round number is easier to keep in mind than a tight one.
MAX_PAYLOAD_BYTES = 30_000_000

# Added to each reply's text for the role, the content list, and the commas:
# 41 bytes in a Converse message, and 57 for a user message and 34 for an
# assistant one in an OpenAI-style one.
_MESSAGE_OVERHEAD = 64


def file_payload_bytes(size: int, *, overhead_bytes: int) -> int:
    """
    Say what a file of this size costs the payload.

    The request carries base64, which grows 4/3 and pads to a multiple of
    four.

    Args:
        size (int): The file's size in bytes, from Slack's metadata.
        overhead_bytes (int): What the JSON around one file's content adds,
            at most, in the caller's request shape.

    Returns:
        int: The bytes the file's content adds to the payload.
    """
    return 4 * ((size + 2) // 3) + overhead_bytes


def reply_payload_bytes(
    reply: dict,
    *,
    bot_user_id: str | None,
    display_names: Mapping[str, str],
    masks: Masks = (),
) -> int:
    """
    Say what a reply's text costs the payload.

    Counted as `json.dumps` encodes it, so quoting and escaping count as
    they will travel — a Japanese character leaves as six ASCII bytes, not
    three. The text is the one `build_reply_text` makes, because what the
    payload carries is not what Slack stores: a reply is read from its
    blocks, where a table comes back a table and not the summary line Slack
    left in its `text`, and a person's `*bold*` leaves as `**bold**`, growing
    a reply written mostly in emphasis by half again.

    Args:
        reply (dict): A Slack reply.
        bot_user_id (str | None): The bot's own user ID.
        display_names (Mapping[str, str]): Names by Slack ID, so that what
            is counted is the text as it will be sent — a name is rarely
            the length of the ID it stands in for.
        masks (Masks): The same as given to
            `build_reply_text`.

    Returns:
        int: The bytes the reply's message adds to the payload.
    """
    text = build_reply_text(
        reply, bot_user_id=bot_user_id, display_names=display_names, masks=masks
    )
    return len(json.dumps(text)) + _MESSAGE_OVERHEAD


def compact_to_payload_budget(
    replies: list[dict],
    selections: list[FileToFetch],
    *,
    bot_user_id: str | None,
    display_names: Mapping[str, str],
    file_overhead_bytes: int,
    masks: Masks = (),
    max_payload_bytes: int = MAX_PAYLOAD_BYTES,
    max_slots_by_modality: Mapping[Modality, int] = MAX_SLOTS_BY_MODALITY,
) -> tuple[list[dict], list[FileToFetch]]:
    """
    Drop from the oldest end until the thread fits one payload.

    Before the size is counted, files go until no modality carries more
    blocks than its slots. A downloaded file goes into every message that
    lists it, so a file two replies carry is two blocks, and a request
    holding more than the model takes is refused whole. Only files go for
    this, never a message, in the same order as below.

    An attachment goes before the message carrying it, and the oldest message
    is emptied before a newer one is touched: the oldest message's last
    attachment first, then the rest of them backwards, then the message
    itself, then on to the next-oldest. A thread loses its old pictures
    before it loses anything anyone said, and loses the oldest of what was
    said before the newest. A file that a newer message also carries is
    not one of the older message's to give up; it stays with the newer one.

    Taking a message's attachments from the end reads its `files` array as
    the order they were attached in, on the view that what someone attached
    first is what they meant most. Slack does not document that order; a
    message posted with three attachments carried them in the order they
    went up, oldest `created` first (measured 2026-08-26, attached one at a
    time). Several picked at once was not part of that, and where the array
    turns out not to follow attachment order, which of a message's
    attachments goes is arbitrary rather than wrong.

    The bot's replies that then open the thread go too (`start_on_a_person`).

    The last remaining reply is never dropped — it carries the post being
    answered — though its own attachments still are. Its text alone always
    fits: Slack truncates a message at 40,000 characters, which is far short
    of the budget even at six bytes each.

    Args:
        replies (list[dict]): Slack replies in chronological order.
        selections (list[FileToFetch]): The files eligible for download.
        bot_user_id (str | None): The bot's own user ID.
        display_names (Mapping[str, str]): Names by Slack ID.
        file_overhead_bytes (int): What the JSON around one file's content
            adds, at most, in the caller's request shape.
        masks (Masks): The same as given to
            `build_reply_text`.
        max_payload_bytes (int): The ceiling for the whole payload.
        max_slots_by_modality (Mapping[Modality, int]): Per-modality block
            limits.

    Returns:
        tuple[list[dict], list[FileToFetch]]: The replies that survive, in
            chronological order, and the files still worth downloading.
    """
    return _within_bytes(
        replies,
        _within_slots(replies, selections, max_slots_by_modality),
        text_bytes=[
            reply_payload_bytes(
                reply,
                bot_user_id=bot_user_id,
                display_names=display_names,
                masks=masks,
            )
            for reply in replies
        ],
        bot_user_id=bot_user_id,
        file_overhead_bytes=file_overhead_bytes,
        max_payload_bytes=max_payload_bytes,
    )


def _within_slots(
    replies: list[dict],
    files: list[FileToFetch],
    max_slots_by_modality: Mapping[Modality, int],
) -> list[FileToFetch]:
    """Drop the oldest files until no modality carries more blocks than its slots."""
    kept = files
    while over := _modalities_past_slots(replies, kept, max_slots_by_modality):
        kept = _without_oldest_file_in(replies, kept, over)
    return kept


def _within_bytes(
    replies: list[dict],
    files: list[FileToFetch],
    *,
    text_bytes: list[int],
    bot_user_id: str | None,
    file_overhead_bytes: int,
    max_payload_bytes: int,
) -> tuple[list[dict], list[FileToFetch]]:
    """
    Drop files and messages from the oldest end until the rest fits.

    `text_bytes` says what each reply's text costs.
    """
    sizes = _file_sizes_by_id(replies)
    while (
        replies
        and sum(text_bytes[-len(replies) :])
        + _attached_bytes(replies, files, sizes, file_overhead_bytes)
        > max_payload_bytes
    ):
        fewer = _without_last_file_of(replies[0], replies[1:], files)
        if len(fewer) < len(files):
            files = fewer
        elif len(replies) > 1:
            replies = start_on_a_person(replies[1:], bot_user_id=bot_user_id)
            files = _listed_in(replies, files)
        else:
            break
    return replies, files


def _listed_in(replies: list[dict], files: list[FileToFetch]) -> list[FileToFetch]:
    """Give the files that any of the replies still lists."""
    listed = {file_id for reply in replies for file_id in _file_ids_of(reply)}
    return [selection for selection in files if selection.file_id in listed]


def _attached_bytes(
    replies: list[dict],
    kept_files: list[FileToFetch],
    sizes: Mapping[str, int],
    overhead_bytes: int,
) -> int:
    """
    Count the files the way they are attached to the messages.

    A downloaded file goes into every message that lists it, so a file that
    several replies carry costs the payload once per reply.
    """
    kept_ids = {selection.file_id for selection in kept_files}
    return sum(
        file_payload_bytes(sizes.get(file_id, 0), overhead_bytes=overhead_bytes)
        for reply in replies
        for file_id in _file_ids_of(reply)
        if file_id in kept_ids
    )


def _modalities_past_slots(
    replies: list[dict],
    kept_files: list[FileToFetch],
    max_slots_by_modality: Mapping[Modality, int],
) -> set[Modality]:
    """Name the modalities whose blocks, one per listing, pass their slots."""
    modality_of = {selection.file_id: selection.modality for selection in kept_files}
    blocks = Counter(
        modality_of[file_id]
        for reply in replies
        for file_id in _file_ids_of(reply)
        if file_id in modality_of
    )
    return {
        modality
        for modality, count in blocks.items()
        if count > max_slots_by_modality.get(modality, 0)
    }


def _without_oldest_file_in(
    replies: list[dict], kept_files: list[FileToFetch], modalities: set[Modality]
) -> list[FileToFetch]:
    """
    Give the files without the oldest message's last kept one of these modalities.

    A file that a newer message also carries is passed over, as in
    `_without_last_file_of`. The newest message listing such a file has no
    newer one carrying it, so there is always one to drop.
    """
    modality_of = {selection.file_id: selection.modality for selection in kept_files}
    dropped = next(
        (
            file_id
            for index, reply in enumerate(replies)
            for file_id in reversed(_file_ids_of(reply))
            if modality_of.get(file_id) in modalities
            and not any(
                file_id in _file_ids_of(newer) for newer in replies[index + 1 :]
            )
        ),
        None,
    )
    return [s for s in kept_files if s.file_id != dropped]


def _without_last_file_of(
    reply: dict, newer_replies: list[dict], kept_files: list[FileToFetch]
) -> list[FileToFetch]:
    """
    Give the files without the reply's last still-kept one, if it has one of its own.

    A file that a newer reply also carries is left alone: the download feeds
    every message listing it, so dropping it here would take it from the
    newer reply too. It leaves this reply's cost when the reply itself goes.
    """
    newer_ids = {file_id for newer in newer_replies for file_id in _file_ids_of(newer)}
    kept_ids = {selection.file_id for selection in kept_files}
    dropped = next(
        (
            file_id
            for file_id in reversed(_file_ids_of(reply))
            if file_id in kept_ids and file_id not in newer_ids
        ),
        None,
    )
    return [s for s in kept_files if s.file_id != dropped]


def _file_ids_of(reply: dict) -> list[str]:
    ids = (text_in(file, "id") for file in files_of(reply))
    return [file_id for file_id in ids if file_id is not None]


def _file_sizes_by_id(replies: list[dict]) -> dict[str, int]:
    """Read each file's size, where Slack names one; a selected file has one."""
    return {
        file_id: size
        for reply in replies
        for file in files_of(reply)
        if (file_id := text_in(file, "id")) is not None
        and isinstance(size := file.get("size"), int)
    }
