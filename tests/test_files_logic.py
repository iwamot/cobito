from __future__ import annotations

import pytest

from cobito._files_logic import (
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


def test_image_is_selected_with_format_from_mimetype():
    replies = [{"user": "U1", "files": [_file("F1", "image/jpeg", "F1.jpg")]}]

    result = _select(replies)

    assert result == [
        FileToFetch(
            file_id="F1",
            url="https://files.slack.com/F1",
            modality="image",
            format="jpeg",
            name="F1.jpg",
            editable=False,
        )
    ]


@pytest.mark.parametrize(
    ("editable", "expected"),
    [
        # An uploaded file, which Slack marks as not editable.
        (False, False),
        # A snippet, whose content changes under the same ID when edited.
        (True, True),
        # A file Slack says nothing about is not taken as fixed.
        (None, True),
        ("false", True),
        (0, True),
    ],
)
def test_only_a_file_marked_not_editable_is_taken_as_fixed(editable, expected):
    file = _file("F1", "text/plain")
    if editable is None:
        del file["editable"]
    else:
        file["editable"] = editable

    [result] = _select([{"user": "U1", "files": [file]}])

    assert result.editable is expected


def test_document_formats_are_selected():
    replies = [
        {
            "user": "U1",
            "files": [
                _file("F1", "application/pdf"),
                _file(
                    "F2",
                    "application/vnd.openxmlformats-officedocument"
                    ".wordprocessingml.document",
                ),
                _file("F3", "text/plain"),
            ],
        }
    ]

    result = _select(replies)

    assert [(s.file_id, s.modality, s.format) for s in result] == [
        ("F1", "document", "pdf"),
        ("F2", "document", "docx"),
        ("F3", "document", "txt"),
    ]


def test_video_is_selected():
    replies = [{"user": "U1", "files": [_file("F1", "video/mp4")]}]

    result = _select(replies)

    assert [(s.modality, s.format) for s in result] == [("video", "mp4")]


def test_shared_mpeg_mime_type_resolves_to_the_first_listed_format():
    replies = [{"user": "U1", "files": [_file("F1", "video/mpeg")]}]

    assert _select(replies)[0].format == "mpeg"


def test_no_allowed_modalities_select_nothing():
    replies = [
        {
            "user": "U1",
            "files": [_file("F1", "image/png"), _file("F2", "application/pdf")],
        }
    ]

    assert _select(replies, allowed_modalities=()) == []


def test_file_with_disallowed_modality_is_skipped():
    replies = [
        {
            "user": "U1",
            "files": [_file("F1", "image/png"), _file("F2", "application/pdf")],
        }
    ]

    result = _select(replies, allowed_modalities=("document",))

    assert [s.file_id for s in result] == ["F2"]


def test_unsupported_mimetype_is_skipped():
    replies = [{"user": "U1", "files": [_file("F1", "image/bmp")]}]

    assert _select(replies) == []


def test_file_missing_id_or_url_is_skipped():
    replies = [
        {"user": "U1", "files": [{"mimetype": "image/png", "url_private": "u"}]},
        {"user": "U1", "files": [{"id": "F1", "mimetype": "image/png"}]},
    ]

    assert _select(replies) == []


def test_missing_name_becomes_none():
    replies = [
        {
            "user": "U1",
            "files": [
                {
                    "id": "F1",
                    "mimetype": "image/png",
                    "url_private": "u",
                    "name": 1,
                    "size": 1024,
                }
            ],
        }
    ]

    assert _select(replies)[0].name is None


def test_bot_posts_are_excluded():
    replies = [
        {"user": "U_BOT", "files": [_file("F1", "image/png")]},
        {"user": "U1", "bot_id": "B1", "files": [_file("F2", "image/png")]},
    ]

    assert _select(replies) == []


def test_slots_prefer_recent_replies():
    replies = [
        {"user": "U1", "files": [_file("F_old", "application/pdf")]},
        {"user": "U1", "files": [_file("F_mid", "application/pdf")]},
        {"user": "U1", "files": [_file("F_new", "application/pdf")]},
    ]

    result = _select(replies, max_slots_by_modality={"document": 2})

    assert [selection.file_id for selection in result] == ["F_new", "F_mid"]


def test_slots_are_tracked_per_modality():
    replies = [
        {
            "user": "U1",
            "files": [_file("F1", "application/pdf"), _file("F2", "image/png")],
        },
        {
            "user": "U1",
            "files": [_file("F3", "application/pdf"), _file("F4", "image/png")],
        },
    ]

    result = _select(replies, max_slots_by_modality={"document": 1, "image": 20})

    modalities = {selection.file_id: selection.modality for selection in result}
    assert modalities == {"F3": "document", "F2": "image", "F4": "image"}


def test_video_slot_limit_is_one():
    replies = [
        {"user": "U1", "files": [_file("F_old", "video/mp4")]},
        {"user": "U1", "files": [_file("F_new", "video/webm")]},
    ]

    result = _select(replies)

    assert [selection.file_id for selection in result] == ["F_new"]


def test_file_at_the_size_limit_is_selected():
    limit = MAX_BYTES_BY_MODALITY["image"]
    replies = [{"user": "U1", "files": [_file("F1", "image/png", size=limit)]}]

    assert [s.file_id for s in _select(replies)] == ["F1"]


def test_empty_file_is_skipped():
    replies = [{"user": "U1", "files": [_file("F1", "image/png", size=0)]}]

    assert _select(replies) == []


def test_oversized_file_is_skipped():
    replies = [
        {
            "user": "U1",
            "files": [
                _file("F1", "image/png", size=MAX_BYTES_BY_MODALITY["image"] + 1),
                _file(
                    "F2",
                    "application/pdf",
                    size=MAX_BYTES_BY_MODALITY["document"] + 1,
                ),
                _file("F3", "video/mp4", size=MAX_BYTES_BY_MODALITY["video"] + 1),
            ],
        }
    ]

    assert _select(replies) == []


def test_oversized_file_does_not_consume_a_slot():
    replies = [
        {"user": "U1", "files": [_file("F_old", "application/pdf")]},
        {
            "user": "U1",
            "files": [
                _file(
                    "F_new",
                    "application/pdf",
                    size=MAX_BYTES_BY_MODALITY["document"] + 1,
                )
            ],
        },
    ]

    result = _select(replies, max_slots_by_modality={"document": 1})

    assert [s.file_id for s in result] == ["F_old"]


def test_file_with_missing_or_invalid_size_is_skipped():
    file_without_size = _file("F1", "image/png")
    del file_without_size["size"]
    file_with_str_size = _file("F2", "image/png")
    file_with_str_size["size"] = "1024"
    replies = [{"user": "U1", "files": [file_without_size, file_with_str_size]}]

    assert _select(replies) == []


def test_replies_without_files_are_skipped():
    assert _select([{"user": "U1", "text": "hi"}, {"user": "U1", "files": "x"}]) == []


def test_non_dict_file_entry_is_skipped():
    assert _select([{"user": "U1", "files": ["x"]}]) == []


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
