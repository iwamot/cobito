from __future__ import annotations

import pytest

from cobito._files_logic import (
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

ALL: tuple[Modality, ...] = ("image", "document", "video")
URL = "https://files.slack.com/files-pri/T1-F1/report"


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("image", ("image",)),
        ("image,document,video", ("image", "document", "video")),
        ("video,image", ("video", "image")),
        (" IMAGE , Document", ("image", "document")),
        ("image,video,image, IMAGE ", ("image", "video")),
        (",image,,  ,video,", ("image", "video")),
        ("", ()),
        ("  ", ()),
        (",", ()),
    ],
)
def test_parse_file_input_modalities(value: str, expected: tuple[Modality, ...]):
    assert parse_file_input_modalities(value) == expected


@pytest.mark.parametrize(
    ("value", "message"),
    [
        (
            "png",
            (
                "FILE_INPUT_MODALITIES contains an unsupported modality 'png'"
                " (supported: image, document, video)"
            ),
        ),
        (
            "image, Images ,video",
            (
                "FILE_INPUT_MODALITIES contains an unsupported modality 'images'"
                " (supported: image, document, video)"
            ),
        ),
        (
            "image document,",
            (
                "FILE_INPUT_MODALITIES contains an unsupported modality 'image document'"
                " (supported: image, document, video)"
            ),
        ),
    ],
)
def test_parse_file_input_modalities_of_anything_else(value: str, message: str):
    refused = parse_file_input_modalities(value)

    assert isinstance(refused, ValueError)
    assert str(refused) == message


@pytest.mark.parametrize(
    ("mime_type", "allowed", "expected"),
    [
        ("image/png", ALL, ("png", "image")),
        ("image/jpeg", ALL, ("jpeg", "image")),
        ("image/gif", ALL, ("gif", "image")),
        ("image/webp", ALL, ("webp", "image")),
        ("application/pdf", ALL, ("pdf", "document")),
        ("text/csv", ALL, ("csv", "document")),
        ("application/msword", ALL, ("doc", "document")),
        (
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            ALL,
            ("docx", "document"),
        ),
        ("application/vnd.ms-excel", ALL, ("xls", "document")),
        (
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            ALL,
            ("xlsx", "document"),
        ),
        ("text/html", ALL, ("html", "document")),
        ("text/plain", ALL, ("txt", "document")),
        ("text/markdown", ALL, ("md", "document")),
        ("video/x-matroska", ALL, ("mkv", "video")),
        ("video/quicktime", ALL, ("mov", "video")),
        ("video/mp4", ALL, ("mp4", "video")),
        ("video/webm", ALL, ("webm", "video")),
        ("video/x-flv", ALL, ("flv", "video")),
        # The type of `mpg` too.
        ("video/mpeg", ALL, ("mpeg", "video")),
        ("video/x-ms-wmv", ALL, ("wmv", "video")),
        ("video/3gpp", ALL, ("three_gp", "video")),
        # Of a modality that is allowed, or is not.
        ("image/png", ("image",), ("png", "image")),
        ("image/png", ("document", "video"), None),
        ("application/pdf", ("document",), ("pdf", "document")),
        ("application/pdf", ("image", "video"), None),
        ("video/mp4", ("video",), ("mp4", "video")),
        ("video/mp4", ("image", "document"), None),
        ("image/png", (), None),
        # Types Converse has no format for, and none at all.
        ("image/bmp", ALL, None),
        ("binary/octet-stream", ALL, None),
        ("", ALL, None),
        (None, ALL, None),
        (1, ALL, None),
    ],
)
def test_resolve_format(
    mime_type: object,
    allowed: tuple[Modality, ...],
    expected: tuple[str, Modality] | None,
):
    assert _resolve_format(mime_type, allowed) == expected


@pytest.mark.parametrize(
    ("file", "url", "expected"),
    [
        ({"mode": "hosted", "is_external": False}, URL, True),
        ({"mode": "snippet", "is_external": False}, URL, True),
        ({"mode": "post"}, URL, True),
        ({"is_external": False}, URL, True),
        ({}, URL, True),
        ({}, "https://FILES.Slack.com/files-pri/T1-F1/report", True),
        # Kept elsewhere by an app, which chose the URL.
        ({"mode": "external", "is_external": True}, URL, False),
        ({"mode": "external"}, URL, False),
        ({"is_external": True}, URL, False),
        # Not sent encrypted.
        ({}, "http://files.slack.com/files-pri/T1-F1/report", False),
        # Another host.
        ({}, "https://evil.example/files-pri/T1-F1/report", False),
        ({}, "https://evil.example/files.slack.com/report", False),
        ({}, "https://evil.example/?https://files.slack.com/report", False),
        ({}, "https://evil.example/#@files.slack.com/report", False),
        ({}, "https://files.slack.com.example.com/report", False),
        ({}, "https://files.slack.com@evil.example/report", False),
        ({}, "https://files.slack.com:443@evil.example/report", False),
        ({}, "https://evil-files.slack.com/report", False),
        ({}, "https://slack.com.evil.example/report", False),
        # No whole URL, or none at all.
        ({}, "//files.slack.com/report", False),
        ({}, "files.slack.com/report", False),
        ({}, "https://[files.slack.com/report", False),
        ({}, "", False),
    ],
)
def test_is_kept_by_slack(file: dict, url: str, expected: bool):
    assert _is_kept_by_slack(file, url) is expected


PNG = {
    "id": "F1",
    "url_private": URL,
    "mimetype": "image/png",
    "size": 1024,
    "name": "chart.png",
    "editable": False,
}
NO_VIDEO: tuple[Modality, ...] = ("image", "document")
SIZES: dict[Modality, int] = {"image": 2000, "document": 3000}


@pytest.mark.parametrize(
    ("file", "expected"),
    [
        (PNG, FileToFetch("F1", URL, "image", "png", "chart.png", editable=False)),
        (
            {**PNG, "mimetype": "application/pdf", "name": "月次 レポート.pdf"},
            FileToFetch(
                "F1", URL, "document", "pdf", "月次 レポート.pdf", editable=False
            ),
        ),
        # The smallest and the largest that fit.
        (
            {**PNG, "size": 1},
            FileToFetch("F1", URL, "image", "png", "chart.png", editable=False),
        ),
        (
            {**PNG, "size": 2000},
            FileToFetch("F1", URL, "image", "png", "chart.png", editable=False),
        ),
        (
            {**PNG, "name": None},
            FileToFetch("F1", URL, "image", "png", None, editable=False),
        ),
        (
            {**PNG, "name": 1},
            FileToFetch("F1", URL, "image", "png", None, editable=False),
        ),
        # Only a file Slack marks as not editable is taken as fixed.
        (
            {**PNG, "editable": True},
            FileToFetch("F1", URL, "image", "png", "chart.png", editable=True),
        ),
        (
            {**PNG, "editable": "false"},
            FileToFetch("F1", URL, "image", "png", "chart.png", editable=True),
        ),
        (
            {**PNG, "editable": 0},
            FileToFetch("F1", URL, "image", "png", "chart.png", editable=True),
        ),
        (
            {"id": "F1", "url_private": URL, "mimetype": "image/png", "size": 1024},
            FileToFetch("F1", URL, "image", "png", None, editable=True),
        ),
    ],
)
def test_select_file(file: dict, expected: FileToFetch):
    selection = _select_file(
        file,
        allowed_modalities=NO_VIDEO,
        max_bytes_by_modality=SIZES,
    )

    assert selection == expected


NO_DOCUMENT_SIZE: dict[Modality, int] = {"image": 2000, "video": 2000}


@pytest.mark.parametrize(
    "file",
    [
        # Too large, empty, or of no size told.
        {**PNG, "size": 2001},
        {**PNG, "size": 0},
        {**PNG, "size": -1},
        {**PNG, "size": None},
        {**PNG, "size": "1024"},
        {"id": "F1", "url_private": URL, "mimetype": "image/png"},
        # Of a modality with no limit given, one not allowed, and none.
        {**PNG, "mimetype": "application/pdf"},
        {**PNG, "mimetype": "video/mp4"},
        {**PNG, "mimetype": "image/bmp"},
        {"id": "F1", "url_private": URL, "size": 1024},
        # Deleted since, and told by its ID alone.
        {"id": "F1", "mode": "tombstone"},
        {"id": "F1", "mode": "file_access", "file_access": "check_file_info"},
        # Not kept by Slack.
        {**PNG, "url_private": "https://example.com/F1"},
        {**PNG, "is_external": True},
        # Not saying which file it is, or where.
        {**PNG, "id": None},
        {**PNG, "id": 1},
        {"url_private": URL, "mimetype": "image/png", "size": 1024},
        {**PNG, "url_private": None},
        {**PNG, "url_private": 1},
        {"id": "F1", "mimetype": "image/png", "size": 1024},
        {},
    ],
)
def test_select_file_that_cannot_be_sent(file: dict):
    selection = _select_file(
        file,
        allowed_modalities=NO_VIDEO,
        max_bytes_by_modality=NO_DOCUMENT_SIZE,
    )

    assert selection is None


A = {"id": "FA"}
B = {"id": "FB"}
C = {"id": "FC"}


@pytest.mark.parametrize(
    ("replies", "bot_user_id", "expected"),
    [
        ([], "U_BOT", []),
        # The newest reply first, its files in their order.
        (
            [{"user": "U1", "files": [A]}, {"user": "U2", "files": [B, C]}],
            "U_BOT",
            [B, C, A],
        ),
        # The bot's own reply, and another app's.
        (
            [
                {"user": "U_BOT", "files": [A]},
                {"user": "U3", "bot_id": "B1", "files": [B]},
                {"user": "U1", "files": [C]},
            ],
            "U_BOT",
            [C],
        ),
        # With the bot's ID unknown, its reply is anyone's.
        (
            [
                {"user": "U_BOT", "files": [A]},
                {"user": "U3", "bot_id": "B1", "files": [B]},
            ],
            None,
            [A],
        ),
        # Replies with no files, or with odd ones.
        (
            [
                {"user": "U1"},
                {"user": "U1", "files": []},
                {"user": "U1", "files": None},
                {"user": "U1", "files": "x"},
                {"files": ["x", A, None]},
            ],
            "U_BOT",
            [A],
        ),
    ],
)
def test_files_from_people(
    replies: list[dict], bot_user_id: str | None, expected: list[dict]
):
    assert _files_from_people(replies, bot_user_id) == expected


def _file(file_id: str, mimetype: str, size: int = 1000) -> dict:
    return {**PNG, "id": file_id, "mimetype": mimetype, "size": size}


DOC1 = _file("D1", "application/pdf")
DOC2 = _file("D2", "application/pdf")
DOC3 = _file("D3", "application/pdf")
LARGE = _file("DX", "application/pdf", 1001)
IMAGE = _file("I1", "image/png")
VIDEO = _file("V1", "video/mp4")
SLOTS: dict[Modality, int] = {"image": 1, "document": 2}
ONE_KILOBYTE: dict[Modality, int] = {"image": 1000, "document": 1000, "video": 1000}
DOC1_TAKEN = FileToFetch("D1", URL, "document", "pdf", "chart.png", editable=False)
DOC2_TAKEN = FileToFetch("D2", URL, "document", "pdf", "chart.png", editable=False)
DOC3_TAKEN = FileToFetch("D3", URL, "document", "pdf", "chart.png", editable=False)
IMAGE_TAKEN = FileToFetch("I1", URL, "image", "png", "chart.png", editable=False)


@pytest.mark.parametrize(
    ("replies", "bot_user_id", "expected"),
    [
        ([], "U_BOT", []),
        ([{"user": "U1", "text": "hi"}], "U_BOT", []),
        ([{"user": "U1", "files": [DOC1, DOC2]}], "U_BOT", [DOC1_TAKEN, DOC2_TAKEN]),
        (
            [{"user": "U1", "files": [DOC1]}, {"user": "U1", "files": [DOC2]}],
            "U_BOT",
            [DOC2_TAKEN, DOC1_TAKEN],
        ),
        # With two slots for documents, the oldest is left out.
        (
            [
                {"user": "U1", "files": [DOC1]},
                {"user": "U1", "files": [DOC2]},
                {"user": "U1", "files": [DOC3]},
            ],
            "U_BOT",
            [DOC3_TAKEN, DOC2_TAKEN],
        ),
        (
            [{"user": "U1", "files": [DOC1, DOC2, DOC3]}],
            "U_BOT",
            [DOC1_TAKEN, DOC2_TAKEN],
        ),
        # What cannot be sent takes no slot.
        (
            [{"user": "U1", "files": [DOC1, LARGE, DOC2]}],
            "U_BOT",
            [DOC1_TAKEN, DOC2_TAKEN],
        ),
        # Each modality has slots of its own, a video none.
        (
            [{"user": "U1", "files": [DOC1, DOC2, VIDEO, IMAGE]}],
            "U_BOT",
            [DOC1_TAKEN, DOC2_TAKEN, IMAGE_TAKEN],
        ),
        # A file attached twice takes a slot each time, and is listed once.
        (
            [
                {"user": "U1", "files": [DOC1]},
                {"user": "U1", "files": [DOC2]},
                {"user": "U1", "files": [DOC2]},
            ],
            "U_BOT",
            [DOC2_TAKEN],
        ),
        (
            [
                {"user": "U1", "files": [DOC2]},
                {"user": "U1", "files": [DOC1]},
                {"user": "U1", "files": [DOC2]},
            ],
            "U_BOT",
            [DOC2_TAKEN, DOC1_TAKEN],
        ),
        # A bot's files are not a person's, and take no slot.
        (
            [
                {"user": "U1", "files": [DOC1]},
                {"user": "U_BOT", "files": [DOC2]},
                {"user": "U2", "bot_id": "B1", "files": [DOC3]},
            ],
            "U_BOT",
            [DOC1_TAKEN],
        ),
        (
            [
                {"user": "U_BOT", "files": [DOC2]},
                {"user": "U2", "bot_id": "B1", "files": [DOC3]},
            ],
            None,
            [DOC2_TAKEN],
        ),
        # Odd files beside one that is not.
        (
            [
                {"user": "U1", "files": None},
                {"user": "U1", "files": "x"},
                {"user": "U1", "files": ["x", DOC1]},
            ],
            "U_BOT",
            [DOC1_TAKEN],
        ),
    ],
)
def test_select_files_to_fetch(
    replies: list[dict], bot_user_id: str | None, expected: list[FileToFetch]
):
    selected = select_files_to_fetch(
        replies,
        bot_user_id=bot_user_id,
        allowed_modalities=ALL,
        max_slots_by_modality=SLOTS,
        max_bytes_by_modality=ONE_KILOBYTE,
    )

    assert selected == expected


def _posted(files: list[dict]) -> list[dict]:
    """A thread with these files of a person's, and one of the bot's."""
    return [{"user": "U1", "files": files}, {"user": "U_BOT", "files": [DOC3]}]


@pytest.mark.parametrize(
    ("replies", "bot_scopes", "allowed", "expected"),
    [
        (_posted([DOC1, IMAGE]), ["files:read"], ALL, [DOC1_TAKEN, IMAGE_TAKEN]),
        (
            _posted([DOC1, IMAGE]),
            ["chat:write", "files:read"],
            ("image",),
            [IMAGE_TAKEN],
        ),
        # File input is disabled.
        (_posted([DOC1, IMAGE]), ["files:read"], (), []),
        # The bot may not read files.
        (_posted([DOC1, IMAGE]), ["chat:write"], ALL, []),
        (_posted([DOC1, IMAGE]), [], ALL, []),
        (_posted([DOC1, IMAGE]), None, ALL, []),
        # At most five documents, 20 images and one video.
        (_posted([DOC1] * 5 + [DOC2]), ["files:read"], ALL, [DOC1_TAKEN]),
        (_posted([DOC1] * 4 + [DOC2]), ["files:read"], ALL, [DOC1_TAKEN, DOC2_TAKEN]),
        (
            _posted([IMAGE] * 20 + [_file("I2", "image/png")]),
            ["files:read"],
            ALL,
            [IMAGE_TAKEN],
        ),
        (
            _posted([IMAGE] * 19 + [_file("I2", "image/png")]),
            ["files:read"],
            ALL,
            [
                IMAGE_TAKEN,
                FileToFetch("I2", URL, "image", "png", "chart.png", editable=False),
            ],
        ),
        (
            _posted([VIDEO, _file("V2", "video/mp4")]),
            ["files:read"],
            ALL,
            [FileToFetch("V1", URL, "video", "mp4", "chart.png", editable=False)],
        ),
        # The largest file of each modality, and one a byte larger.
        (
            _posted(
                [_file("D9", "text/csv", 4_500_001), _file("D1", "text/csv", 4_500_000)]
            ),
            ["files:read"],
            ALL,
            [FileToFetch("D1", URL, "document", "csv", "chart.png", editable=False)],
        ),
        (
            _posted(
                [
                    _file("I9", "image/png", 3_932_161),
                    _file("I1", "image/png", 3_932_160),
                ]
            ),
            ["files:read"],
            ALL,
            [IMAGE_TAKEN],
        ),
        (
            _posted(
                [
                    _file("V9", "video/mp4", 18_750_001),
                    _file("V1", "video/mp4", 18_750_000),
                ]
            ),
            ["files:read"],
            ALL,
            [FileToFetch("V1", URL, "video", "mp4", "chart.png", editable=False)],
        ),
    ],
)
def test_select_files(
    replies: list[dict],
    bot_scopes: list[str] | None,
    allowed: tuple[Modality, ...],
    expected: list[FileToFetch],
):
    selected = select_files(
        replies,
        bot_user_id="U_BOT",
        bot_scopes=bot_scopes,
        allowed_modalities=allowed,
    )

    assert selected == expected
