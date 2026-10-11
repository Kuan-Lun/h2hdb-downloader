import pytest

from h2hdb_downloader._queue import (
    random_wocount_max,
    should_attempt_download,
)
from h2hdb_downloader._requests import ManualDownloadRequest, parse_todownload_csv_rows


def test_parse_todownload_csv_rows_blank_gid_is_derived_from_url() -> None:
    rows = [["", "https://exhentai.org/g/1/abc/"], ["42", ""]]
    assert parse_todownload_csv_rows(rows) == [
        ManualDownloadRequest(1, "https://exhentai.org/g/1/abc/"),
        ManualDownloadRequest(42, ""),
    ]


def test_parse_todownload_csv_rows_rejects_mismatched_gid_and_url() -> None:
    with pytest.raises(ValueError, match="42 does not match URL GID 1"):
        parse_todownload_csv_rows([["42", "https://exhentai.org/g/1/abc/"]])


def test_should_attempt_download_skips_settled_gid() -> None:
    assert (
        should_attempt_download(
            is_downloaded=True,
            is_pending=False,
            is_requested=False,
            wocount=0,
            wocount_max=5,
        )
        is False
    )


def test_should_attempt_download_attempts_missing_gid() -> None:
    assert should_attempt_download(
        is_downloaded=False,
        is_pending=False,
        is_requested=False,
        wocount=0,
        wocount_max=5,
    )


def test_should_attempt_download_attempts_pending_or_requested_gid() -> None:
    assert should_attempt_download(
        is_downloaded=True,
        is_pending=True,
        is_requested=False,
        wocount=0,
        wocount_max=5,
    )
    assert should_attempt_download(
        is_downloaded=True,
        is_pending=False,
        is_requested=True,
        wocount=0,
        wocount_max=5,
    )


def test_should_attempt_download_forces_reverify_past_wocount_max() -> None:
    assert should_attempt_download(
        is_downloaded=True,
        is_pending=False,
        is_requested=False,
        wocount=6,
        wocount_max=5,
    )


def test_random_wocount_max_within_expected_range() -> None:
    for _ in range(200):
        value = random_wocount_max()
        assert 1 <= value <= 19
