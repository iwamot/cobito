from __future__ import annotations

from copy import deepcopy
from itertools import permutations, product

import pytest

from cobito._files_logic import (
    CONVERSE_FORMATS,
    MAX_BYTES_BY_MODALITY,
    MAX_DOWNLOAD_ATTEMPTS,
    MAX_SLOTS_BY_MODALITY,
    FileToFetch,
    expected_content_types,
    file_key,
    is_retryable_status,
    parse_file_input_modalities,
    retry_delay_seconds,
    s3_error_code,
    select_files,
    select_files_to_fetch,
)

ALL_MODALITIES = ("image", "document", "video")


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


# --- parse_file_input_modalities ----------------------------------------------


def test_parse_file_input_modalities_splits_and_normalizes():
    assert parse_file_input_modalities("image, DOCUMENT ,video,,image") == (
        "image",
        "document",
        "video",
    )


def test_parse_file_input_modalities_empty_means_disabled():
    assert parse_file_input_modalities("") == ()
    assert parse_file_input_modalities(" , ") == ()


def test_parse_file_input_modalities_rejects_unknown_modality():
    with pytest.raises(ValueError, match="unsupported modality 'png'"):
        parse_file_input_modalities("image,png")


# --- expected_content_types --------------------------------------------------


def test_expected_content_types_are_the_mapped_mime_types():
    assert expected_content_types("png") == ["image/png"]
    assert expected_content_types("mp4") == ["video/mp4"]


def test_expected_content_types_for_pdf_allow_generic_binary():
    assert expected_content_types("pdf") == ["application/pdf", "binary/octet-stream"]


# --- is_retryable_status -----------------------------------------------------


def test_rate_limiting_is_worth_another_attempt():
    assert is_retryable_status(429) is True


def test_server_side_failures_are_worth_another_attempt():
    assert is_retryable_status(500) is True
    assert is_retryable_status(503) is True
    assert is_retryable_status(599) is True


def test_a_refusal_stays_a_refusal():
    assert is_retryable_status(401) is False
    assert is_retryable_status(403) is False
    assert is_retryable_status(404) is False


def test_statuses_outside_the_server_range_are_not_retried():
    assert is_retryable_status(302) is False
    assert is_retryable_status(600) is False


# --- retry_delay_seconds -----------------------------------------------------


def test_the_delay_doubles_per_attempt():
    assert retry_delay_seconds(1) == 0.5
    assert retry_delay_seconds(2) == 1.0
    assert retry_delay_seconds(3) == 2.0


def test_every_retry_the_attempt_limit_allows_has_a_delay():
    delays = [
        retry_delay_seconds(attempt) for attempt in range(1, MAX_DOWNLOAD_ATTEMPTS)
    ]

    assert delays == sorted(delays)
    assert all(delay > 0 for delay in delays)


# --- select_files_to_fetch ---------------------------------------------------

# A file's fields as Slack may give them, and what the selection must read
# from each. `_MISSING` leaves the key out.
_MISSING = object()

_MIME_TYPES = [
    *(mime for _, mimes in CONVERSE_FORMATS.values() for mime in mimes),
    "image/bmp",
    "binary/octet-stream",
    _MISSING,
    1,
]
_SIZES = [
    _MISSING,
    "1024",
    0,
    1,
    *(n for limit in MAX_BYTES_BY_MODALITY.values() for n in (limit, limit + 1)),
]
_IDENTITIES = [("F1", "u"), (_MISSING, "u"), ("F1", _MISSING), (1, "u")]
_NAMES = ["F1.jpg", "月次 レポート.pdf", _MISSING, 1]
_EDITABLES = [False, True, _MISSING, "false", 0]
_MODALITY_SETS = [
    tuple(m for m, keep in zip(ALL_MODALITIES, mask, strict=True) if keep)
    for mask in product((False, True), repeat=3)
]


def _entry(**fields: object) -> dict:
    return {key: value for key, value in fields.items() if value is not _MISSING}


def _expected(file: dict, allowed: tuple) -> FileToFetch | None:
    """What the docstring says one file comes to, read field by field."""
    file_id, url, mime = file.get("id"), file.get("url_private"), file.get("mimetype")
    if not isinstance(file_id, str) or not isinstance(url, str):
        return None
    formats = [
        (name, modality)
        for name, (modality, mimes) in CONVERSE_FORMATS.items()
        if modality in allowed and mime in mimes
    ]
    if not formats:
        return None
    # `mpeg` and `mpg` share a MIME type; the first listed wins.
    file_format, modality = formats[0]
    size = file.get("size")
    if type(size) is not int or not 0 < size <= MAX_BYTES_BY_MODALITY[modality]:
        return None
    name = file.get("name")
    return FileToFetch(
        file_id=file_id,
        url=url,
        modality=modality,
        format=file_format,
        name=name if isinstance(name, str) else None,
        editable=file.get("editable") is not False,
    )


def test_one_file_is_selected_exactly_when_it_can_be_sent():
    for mime, size, (file_id, url), allowed in product(
        _MIME_TYPES, _SIZES, _IDENTITIES, _MODALITY_SETS
    ):
        file = _entry(
            id=file_id, url_private=url, mimetype=mime, size=size, name="F1.jpg"
        )
        replies = [{"user": "U1", "files": [file]}]
        before = deepcopy(replies)
        expected = _expected(file, allowed)

        result = _select(replies, allowed_modalities=allowed)

        assert result == ([] if expected is None else [expected]), (file, allowed)
        assert replies == before


def test_a_selected_file_carries_its_name_and_whether_it_can_change():
    # Only a file Slack marks as not editable is taken as fixed: a snippet
    # changes under the same ID when edited.
    for name, editable, mime in product(
        _NAMES, _EDITABLES, ["image/jpeg", "application/pdf", "video/mp4"]
    ):
        file = _entry(
            id="F1",
            url_private="u",
            mimetype=mime,
            size=1024,
            name=name,
            editable=editable,
        )

        assert _select([{"user": "U1", "files": [file]}]) == [
            _expected(file, ALL_MODALITIES)
        ]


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
# the selection may take: the bot's own, another app's, and malformed ones.
_PERSON_FILES = [list(ids) for count in range(3) for ids in permutations(_POOL, count)]
_OTHER_REPLIES = [
    {"user": "U_BOT", "files": [_POOL["D1"]]},
    {"user": "U1", "bot_id": "B1", "files": [_POOL["D1"]]},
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
    # What each file that can be sent comes to alone, which the selection
    # must agree with.
    alone = {
        id(f): selection
        for f in _POOL.values()
        if (selection := _expected(f, ALL_MODALITIES)) is not None
    }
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
                    alone[id(file)]
                    for reply in reversed(replies)
                    if "bot_id" not in reply
                    and (bot_user_id is None or reply["user"] != bot_user_id)
                    and isinstance(reply.get("files"), list)
                    for file in reply["files"]
                    if id(file) in alone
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


# --- select_files ---------------------------------------------------------------


def test_select_files_is_off_with_no_modalities():
    replies = [{"user": "U1", "files": [_file("F1", "image/png")]}]

    assert (
        select_files(
            replies,
            bot_user_id="U_BOT",
            bot_scopes=["files:read"],
            allowed_modalities=(),
        )
        == []
    )


def test_select_files_needs_the_files_read_scope():
    replies = [{"user": "U1", "files": [_file("F1", "image/png")]}]

    for scopes in (None, [], ["chat:write"]):
        assert (
            select_files(
                replies,
                bot_user_id="U_BOT",
                bot_scopes=scopes,
                allowed_modalities=ALL_MODALITIES,
            )
            == []
        )


def test_select_files_selects_within_the_limits():
    replies = [
        {"user": "U_BOT", "files": [_file("F_BOT", "image/png")]},
        {"user": "U1", "files": [_file("F1", "image/png"), _file("F2", "video/mp4")]},
    ]

    selected = select_files(
        replies,
        bot_user_id="U_BOT",
        bot_scopes=["chat:write", "files:read"],
        allowed_modalities=("image",),
    )

    assert [s.file_id for s in selected] == ["F1"]


# --- file_key / s3_error_code ------------------------------------------------


def _kept(name: str | None = "chart.png", file_id: str = "F1") -> FileToFetch:
    return FileToFetch(
        file_id=file_id,
        url=f"https://files.slack.com/files-pri/T1-{file_id}/chart.png",
        modality="image",
        format="png",
        name=name,
        editable=False,
    )


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        # The name comes last, so whoever is handed the object can tell its
        # type from it.
        ("chart.png", "slack-files/T1/F1/chart.png"),
        # A name with a space or a non-ASCII letter is kept as Slack gives it.
        ("月次 レポート.png", "slack-files/T1/F1/月次 レポート.png"),
        # A file without a name is named by its ID.
        (None, "slack-files/T1/F1/F1"),
        ("", "slack-files/T1/F1/F1"),
    ],
)
def test_a_file_is_kept_under_its_workspace_and_id(name, expected):
    assert file_key("T1", _kept(name)) == expected


def test_files_of_the_same_name_are_kept_apart():
    assert file_key("T1", _kept()) != file_key("T1", _kept(file_id="F2"))
    assert file_key("T1", _kept()) != file_key("T2", _kept())


class _AwsError(Exception):
    def __init__(self, response: object) -> None:
        super().__init__("failed")
        self.response = response


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        # What botocore's ClientError carries for a key not kept yet.
        (_AwsError({"Error": {"Code": "NoSuchKey"}}), "NoSuchKey"),
        # And for one read without s3:ListBucket.
        (_AwsError({"Error": {"Code": "AccessDenied"}}), "AccessDenied"),
        # Errors that carry no code: a connection failure, and shapes
        # botocore does not make.
        (TimeoutError(), None),
        (_AwsError(None), None),
        (_AwsError({}), None),
        (_AwsError({"Error": "NoSuchKey"}), None),
    ],
)
def test_the_aws_error_code_is_read_from_the_error(error, expected):
    assert s3_error_code(error) == expected
