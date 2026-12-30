from __future__ import annotations

from collections.abc import Callable
from copy import deepcopy
from itertools import permutations, product

from cobito._files_logic import (
    CONVERSE_FORMATS,
    MAX_BYTES_BY_MODALITY,
    MAX_SLOTS_BY_MODALITY,
    FileToFetch,
    Modality,
    _files_from_people,
    _is_kept_by_slack,
    _resolve_format,
    _select_file,
    parse_file_input_modalities,
    select_files,
    select_files_to_fetch,
)

ALL_MODALITIES: tuple[Modality, ...] = ("image", "document", "video")


def _select(replies: list[dict], **overrides: object) -> list[FileToFetch]:
    kwargs: dict = {
        "bot_user_id": "U_BOT",
        "allowed_modalities": ALL_MODALITIES,
        "max_slots_by_modality": MAX_SLOTS_BY_MODALITY,
        "max_bytes_by_modality": MAX_BYTES_BY_MODALITY,
    }
    kwargs.update(overrides)
    return select_files_to_fetch(replies, **kwargs)


def _file(
    file_id: str, mimetype: str, name: str | None = None, size: int = 1024
) -> dict:
    return {
        "id": file_id,
        "mimetype": mimetype,
        "url_private": f"https://files.slack.com/{file_id}",
        "name": name if name is not None else f"{file_id}.bin",
        "size": size,
        "editable": False,
    }


def test_the_modalities_are_those_named_once_each_in_order():
    tokens = {
        "image": "image",
        " IMAGE ": "image",
        "Document": "document",
        "video": "video",
        "": None,
        "  ": None,
    }
    for count in range(1, 5):
        for named in product(tokens, repeat=count):
            meant = [tokens[token] for token in named if tokens[token]]

            assert parse_file_input_modalities(",".join(named)) == tuple(
                dict.fromkeys(meant)
            ), named


def test_a_value_naming_anything_else_is_refused_saying_what():
    for unknown, before, after in product(
        ("png", "images", "image document"), ("", "image,"), ("", ",video", ",")
    ):
        refused = parse_file_input_modalities(before + unknown + after)
        assert isinstance(refused, ValueError)
        assert f"unsupported modality '{unknown}'" in str(refused)


_URL = "https://files.slack.com/files-pri/T1-F1/report"


# `_MISSING` leaves a key out.
_MISSING = object()


# What a file of each type is sent as, `mpeg` and `mpg` sharing theirs. Of a
# type Converse has no format for, or of none, it is sent as nothing.
_SENT_AS: dict[object, tuple[Modality, str] | None] = {
    "image/bmp": None,
    "binary/octet-stream": None,
    _MISSING: None,
    1: None,
}
for _name, (_modality, _mime_types) in CONVERSE_FORMATS.items():
    for _mime_type in _mime_types:
        _SENT_AS.setdefault(_mime_type, (_modality, _name))


# A file's size, given the most its modality takes, and whether it fits.
_SIZES: list[tuple[Callable[[int], object], bool]] = [
    (lambda most: _MISSING, False),
    (lambda most: None, False),
    (lambda most: "1024", False),
    (lambda most: 0, False),
    (lambda most: 1, True),
    (lambda most: most, True),
    (lambda most: most + 1, False),
]


_MODALITY_SETS = [
    tuple(m for m, keep in zip(ALL_MODALITIES, mask, strict=True) if keep)
    for mask in product((False, True), repeat=3)
]


def _entry(**fields: object) -> dict:
    return {key: value for key, value in fields.items() if value is not _MISSING}


def test_a_file_is_taken_when_its_type_and_size_can_be_sent():
    for (mime, sent), (size, fits), allowed, name, editable in product(
        _SENT_AS.items(),
        _SIZES,
        _MODALITY_SETS,
        ("F1.jpg", "月次 レポート.pdf", None, _MISSING, 1),
        (False, True, _MISSING, "false", 0),
    ):
        most = MAX_BYTES_BY_MODALITY[sent[0]] if sent else 1_000
        file = _entry(
            id="F1",
            url_private=_URL,
            mimetype=mime,
            size=size(most),
            name=name,
            editable=editable,
        )
        taken = _select_file(
            file,
            allowed_modalities=allowed,
            max_bytes_by_modality=MAX_BYTES_BY_MODALITY,
        )
        if sent is None or sent[0] not in allowed or not fits:
            assert taken is None, (file, allowed)
            continue
        modality, file_format = sent
        assert taken == FileToFetch(
            file_id="F1",
            url=_URL,
            modality=modality,
            format=file_format,
            name=name if isinstance(name, str) else None,
            # Only a file Slack marks as not editable is taken as fixed: a
            # snippet changes under the same ID when edited.
            editable=editable is not False,
        ), (file, allowed)


def test_a_file_that_cannot_be_downloaded_is_not_taken():
    for file in (
        # One deleted since, and one an event tells by its ID alone.
        {"id": "F1", "mode": "tombstone"},
        {"id": "F1", "mode": "file_access", "file_access": "check_file_info"},
        {**_file("F1", "image/png"), "url_private": "https://example.com/F1"},
        # What does not say which file it is, or where.
        *(
            _entry(**{**_file("F1", "image/png"), field: value})
            for field, value in product(("id", "url_private"), (_MISSING, None, 1))
        ),
        {},
    ):
        for most in ({}, MAX_BYTES_BY_MODALITY):
            assert (
                _select_file(
                    file, allowed_modalities=ALL_MODALITIES, max_bytes_by_modality=most
                )
                is None
            )


# How Slack marks a file it keeps, and one an app keeps elsewhere.
_KEPT_BY_SLACK = [
    _entry(mode=mode, is_external=external)
    for mode, external in product(
        ("hosted", "snippet", "post", _MISSING), (False, _MISSING)
    )
]


_KEPT_ELSEWHERE = [
    {"mode": "external", "is_external": True, "filetype": "remote"},
    {"mode": "external"},
    {"is_external": True},
]


_ON_SLACKS_HOST = [_URL, _URL.replace("files.slack.com", "FILES.Slack.com")]


_ON_ANOTHER = [
    _URL.replace("https:", "http:"),
    "https://evil.example/files-pri/T1-F1/report",
    "https://evil.example/files.slack.com/report",
    "https://evil.example/?https://files.slack.com/report",
    "https://evil.example/#@files.slack.com/report",
    "https://files.slack.com.example.com/report",
    "https://files.slack.com@evil.example/report",
    "https://files.slack.com:443@evil.example/report",
    "https://evil-files.slack.com/report",
    "https://slack.com.evil.example/report",
    "//files.slack.com/report",
    "files.slack.com/report",
    "",
    # No URL at all.
    "https://[files.slack.com/report",
]


def test_only_a_file_slack_keeps_on_its_own_host_is_sent_the_bot_token():
    for marks, url in product(
        [*_KEPT_BY_SLACK, *_KEPT_ELSEWHERE], [*_ON_SLACKS_HOST, *_ON_ANOTHER]
    ):
        assert _is_kept_by_slack(marks, url) == (
            marks in _KEPT_BY_SLACK and url in _ON_SLACKS_HOST
        ), (marks, url)


# Files a thread may carry: two documents, one too large to send, an image,
# a video. The same ID in two replies is the same file shown twice.
_POOL = {
    "D1": _file("D1", "application/pdf"),
    "D2": _file("D2", "text/plain"),
    "DX": _file("DX", "application/pdf", size=MAX_BYTES_BY_MODALITY["document"] + 1),
    "I1": _file("I1", "image/png"),
    "V1": _file("V1", "video/mp4"),
}


# Replies by a person carrying up to two files, and replies that carry none
# the selection may take: the bot's own, and another app's.
_PERSON_FILES = [list(ids) for count in range(3) for ids in permutations(_POOL, count)]


_OTHER_REPLIES = [
    {"user": "U_BOT", "files": [_POOL["D1"]]},
    {"user": "U1", "bot_id": "B1", "files": [_POOL["D1"]]},
    {"user": "U1", "files": None},
    {"user": "U1", "files": "x"},
    {"user": "U1", "files": ["x"]},
    {"user": "U1", "text": "hi"},
]


_REPLY_SHAPES = [
    *({"user": "U1", "files": [_POOL[i] for i in ids]} for ids in _PERSON_FILES),
    *_OTHER_REPLIES,
]


# The video has no slot; the key is left out, which means none.
_SLOTS = {"image": 1, "document": 2}


def test_each_modality_takes_the_newest_files_its_slots_hold():
    # What each file comes to alone, which the selection must agree with.
    alone = {
        id(file): _select([{"user": "U1", "files": [file]}]) for file in _POOL.values()
    }
    assert [name for name in _POOL if not alone[id(_POOL[name])]] == ["DX"]
    for count in range(1, 4):
        for shapes in product(_REPLY_SHAPES, repeat=count):
            replies = list(shapes)
            before = deepcopy(replies)
            for bot_user_id in ("U_BOT", None):
                result = _select(
                    replies, bot_user_id=bot_user_id, max_slots_by_modality=_SLOTS
                )

                assert replies == before
                # Every file a person shows that can be sent, newest reply
                # first: one a bot posted is not a person's, whoever the bot
                # is.
                listed = [
                    selection
                    for reply in reversed(replies)
                    if "bot_id" not in reply
                    and (bot_user_id is None or reply["user"] != bot_user_id)
                    for file in reply.get("files") or []
                    for selection in alone.get(id(file), [])
                ]
                # Each file once, in the order first shown, as it is
                # selected alone.
                assert result == [s for s in dict.fromkeys(listed) if s in result], (
                    replies
                )
                # A file is selected exactly when one of the times it is
                # shown is among the newest its modality has slots for: a
                # file shown twice takes a slot each time, being attached
                # twice.
                for modality in ALL_MODALITIES:
                    shown = [s for s in listed if s.modality == modality]
                    held = set(shown[: _SLOTS.get(modality, 0)])
                    assert {s for s in result if s.modality == modality} == held, (
                        replies,
                        modality,
                    )


def test_files_are_selected_within_the_limits_once_the_bot_may_read_them():
    for shapes in product(_REPLY_SHAPES, repeat=2):
        replies = list(shapes)
        for scopes, allowed in product(
            (None, [], ["chat:write"], ["files:read"], ["chat:write", "files:read"]),
            ((), ("image",), ALL_MODALITIES),
        ):
            selected = select_files(
                replies,
                bot_user_id="U_BOT",
                bot_scopes=scopes,
                allowed_modalities=allowed,
            )

            readable = scopes is not None and "files:read" in scopes
            assert selected == (
                _select(replies, allowed_modalities=allowed) if readable else []
            ), (replies, scopes, allowed)


def test_a_format_is_told_by_its_type_among_the_modalities_allowed():
    for (mime_type, sent), allowed in product(_SENT_AS.items(), _MODALITY_SETS):
        told = sent is not None and sent[0] in allowed
        assert _resolve_format(mime_type, allowed) == (
            (sent[1], sent[0]) if sent is not None and told else None
        )
    # Every format is told by each of its types, or shares it with an earlier one.
    for modality, mime_types in CONVERSE_FORMATS.values():
        for mime_type in mime_types:
            resolved = _resolve_format(mime_type, ALL_MODALITIES)
            assert resolved is not None
            assert resolved[1] == modality


def test_the_files_of_people_are_listed_those_of_the_newest_reply_first():
    a, b, c, d, e = ({"id": f"F{n}"} for n in range(5))
    people: list[tuple[dict, list[dict]]] = [
        ({"user": "U1", "files": [a, b]}, [a, b]),
        ({"user": "U2", "files": []}, []),
        ({"user": "U2"}, []),
        ({"user": "U2", "files": None}, []),
        ({"user": "U2", "files": "x"}, []),
        ({"files": ["x", c, None]}, [c]),
    ]
    others: list[tuple[dict, list[dict]]] = [
        ({"user": "U_BOT", "files": [d]}, []),
        ({"user": "U3", "bot_id": "B1", "files": [e]}, []),
    ]
    for thread in permutations([*people, *others], 4):
        replies = [reply for reply, _ in thread]
        listed = _files_from_people(replies, "U_BOT")
        assert listed == [file for _, files in reversed(thread) for file in files]
        # With the bot's ID unknown, its reply is anyone's, and an app's is not.
        listed = _files_from_people(replies, None)
        assert (d in listed) == (others[0] in thread)
        assert e not in listed
