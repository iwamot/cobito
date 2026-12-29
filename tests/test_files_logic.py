from __future__ import annotations

from copy import deepcopy
from itertools import pairwise, permutations, product

import pytest

from cobito._files_logic import (
    CONVERSE_FORMATS,
    FILE_KEY_PREFIX,
    MAX_BYTES_BY_MODALITY,
    MAX_SLOTS_BY_MODALITY,
    FileToFetch,
    Modality,
    _is_kept_by_slack,
    _resolve_format,
    _select_file,
    download_refusal,
    expected_content_types,
    file_content_type,
    file_key,
    is_retryable_status,
    parse_file_input_modalities,
    retry_delay_seconds,
    s3_error_code,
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


# --- parse_file_input_modalities ----------------------------------------------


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
        with pytest.raises(ValueError, match=f"unsupported modality '{unknown}'"):
            parse_file_input_modalities(before + unknown + after)


# --- expected_content_types / file_content_type -------------------------------


def test_a_download_may_come_as_its_formats_types_or_as_slack_serves_some():
    # A PDF as plain bytes, and an HTML snippet, which is listed as text.
    served = {"pdf": ["binary/octet-stream"], "txt": ["application/force-download"]}
    for name, (_, mime_types) in CONVERSE_FORMATS.items():
        expected = expected_content_types(name)

        assert expected[: len(mime_types)] == list(mime_types)
        assert expected[len(mime_types) :] == served.get(name, [])
        assert file_content_type(_kept(file_format=name)) in mime_types


# --- is_retryable_status / retry_delay_seconds --------------------------------


def test_only_slowing_down_and_server_failures_are_worth_another_attempt():
    retryable = [status for status in range(100, 1000) if is_retryable_status(status)]

    assert retryable == [429, *range(500, 600)]


# --- download_refusal ---------------------------------------------------------

_URL = "https://files.slack.com/files-pri/T1-F1/report"
_PARAMETERS = ["", ";charset=utf-8", "; charset=utf-8", " ; a=b; c=d"]


def test_a_download_answered_with_a_type_of_its_format_is_the_file():
    for name, parameters in product(CONVERSE_FORMATS, _PARAMETERS):
        expected = expected_content_types(name)
        for mime_type in expected:
            # An HTML page is never the file, even where one was asked for.
            if mime_type != "text/html":
                answered = mime_type + parameters
                assert download_refusal(_URL, 200, answered, expected) is None


def test_a_download_answered_with_anything_else_is_refused_for_good_saying_why():
    others = ["", "application/zip", "image", "image/png2", "x-text/plain"]
    for name, parameters in product(CONVERSE_FORMATS, _PARAMETERS):
        expected = expected_content_types(name)

        page = download_refusal(_URL, 200, "text/html" + parameters, expected)
        assert page is not None
        assert not page.passing
        assert _URL in page.message
        for other in others:
            refusal = download_refusal(_URL, 200, other + parameters, expected)
            assert refusal is not None
            assert not refusal.passing
            assert other + parameters in refusal.message
            # Not being let in is told apart from being given something else.
            assert "permission" in page.message
            assert "permission" not in refusal.message


def test_a_failed_download_is_refused_by_its_status_whatever_it_carries():
    for status, content_type in product(
        range(100, 600), ["", "text/html", "image/png"]
    ):
        if status == 200:
            continue
        refusal = download_refusal(_URL, status, content_type, ["image/png"])

        assert refusal is not None
        assert refusal.passing == is_retryable_status(status)
        assert _URL in refusal.message
        assert str(status) in refusal.message


def test_the_delay_starts_at_half_a_second_and_doubles_per_attempt():
    delays = [retry_delay_seconds(attempt) for attempt in range(1, 20)]

    assert delays[0] == 0.5
    assert all(b == 2 * a for a, b in pairwise(delays))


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
_IDENTITIES = [("F1", _URL), (_MISSING, _URL), ("F1", _MISSING), (1, _URL)]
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
            url_private=_URL,
            mimetype=mime,
            size=1024,
            name=name,
            editable=editable,
        )

        assert _select([{"user": "U1", "files": [file]}]) == [
            _expected(file, ALL_MODALITIES)
        ]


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
]


def test_only_a_file_slack_keeps_on_its_own_host_is_sent_the_bot_token():
    for marks, url in product(
        [*_KEPT_BY_SLACK, *_KEPT_ELSEWHERE], [*_ON_SLACKS_HOST, *_ON_ANOTHER]
    ):
        assert _is_kept_by_slack(marks, url) == (
            marks in _KEPT_BY_SLACK and url in _ON_SLACKS_HOST
        ), (marks, url)


def test_a_file_kept_outside_slack_is_passed_over_and_takes_no_slot():
    kept = _file("F1", "image/png")
    for marks, url in product(_KEPT_ELSEWHERE, [*_ON_SLACKS_HOST, *_ON_ANOTHER]):
        elsewhere = {**_file("F2", "image/png"), **marks, "url_private": url}
        replies = [
            {"user": "U1", "files": [kept]},
            {"user": "U1", "files": [elsewhere]},
        ]

        selected = _select(replies, max_slots_by_modality={"image": 1})

        assert [selection.file_id for selection in selected] == ["F1"], elsewhere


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


# --- file_key / s3_error_code ------------------------------------------------


def _kept(
    name: str | None = "chart.png", file_id: str = "F1", file_format: str = "png"
) -> FileToFetch:
    return FileToFetch(
        file_id=file_id,
        url=f"https://files.slack.com/files-pri/T1-{file_id}/chart.png",
        modality="image",
        format=file_format,
        name=name,
        editable=False,
    )


def test_every_file_is_kept_apart_under_its_workspace_and_ends_with_its_name():
    keys: set[str] = set()
    files = list(
        product(("T1", "T2"), ("F1", "F2"), ("chart.png", "月次 レポート.png", None))
    )
    for team_id, file_id, name in files:
        key = file_key(team_id, _kept(name, file_id))

        assert key.startswith(f"{FILE_KEY_PREFIX}{team_id}/")
        # A file without a name is named by its ID.
        assert key.endswith("/" + (name or file_id))
        assert file_key(team_id, _kept("", file_id)) == file_key(
            team_id, _kept(None, file_id)
        )
        keys.add(key)
    assert len(keys) == len(files)


class _AwsError(Exception):
    def __init__(self, response: object) -> None:
        super().__init__("failed")
        self.response = response


def test_the_aws_error_code_is_read_wherever_there_is_one():
    # AccessDenied is what a key not kept answers without s3:ListBucket.
    for code, more in product(("NoSuchKey", "AccessDenied"), ({}, {"Message": "x"})):
        error = _AwsError({"Error": {"Code": code, **more}, "ResponseMetadata": {}})
        assert s3_error_code(error) == code
    # A connection failure, and shapes botocore does not make.
    for error in (
        TimeoutError(),
        *(_AwsError(r) for r in (None, {}, "x", {"Error": "NoSuchKey"}, {"Error": {}})),
    ):
        assert s3_error_code(error) is None


def test_a_format_is_one_of_its_type_among_the_modalities_allowed():
    for mime_type, allowed in product(_MIME_TYPES, _MODALITY_SETS):
        resolved = _resolve_format(mime_type, allowed)
        taken = {
            name
            for name, (modality, mimes) in CONVERSE_FORMATS.items()
            if modality in allowed and mime_type in mimes
        }
        if resolved is None:
            assert not taken
            continue
        name, modality = resolved
        assert name in taken
        assert CONVERSE_FORMATS[name][0] == modality
    assert _resolve_format("video/mpeg", ALL_MODALITIES) == ("mpeg", "video")


def test_a_file_is_taken_as_slack_describes_it_or_not_at_all():
    for mime_type, size, (file_id, url), name in product(
        _MIME_TYPES, _SIZES, _IDENTITIES, _NAMES
    ):
        file = _entry(
            id=file_id, url_private=url, mimetype=mime_type, size=size, name=name
        )
        for allowed in (ALL_MODALITIES, ("image",), ()):
            assert _select_file(
                file,
                allowed_modalities=allowed,
                max_bytes_by_modality=MAX_BYTES_BY_MODALITY,
            ) == _expected(file, allowed)
        assert (
            _select_file(
                file, allowed_modalities=ALL_MODALITIES, max_bytes_by_modality={}
            )
            is None
        )
    for value in (None, "F1", 1, [], {}):
        assert (
            _select_file(
                value,
                allowed_modalities=ALL_MODALITIES,
                max_bytes_by_modality=MAX_BYTES_BY_MODALITY,
            )
            is None
        )
