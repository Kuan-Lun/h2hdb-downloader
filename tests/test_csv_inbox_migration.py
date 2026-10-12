import json
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from h2hdb_downloader._queue import GalleryQueue

if TYPE_CHECKING:
    from .conftest import FakeDBStore

_SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "migrate-csv-inbox.py"


def migrate(
    source: Path, inbox: Path, *arguments: str
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            sys.executable,
            str(_SCRIPT),
            "--source",
            str(source),
            "--inbox",
            str(inbox),
            *arguments,
        ],
        text=True,
        capture_output=True,
        timeout=10,
        check=False,
    )


def test_preview_then_apply_preserves_originals_and_imports_claims_first(
    tmp_path: Path, queue_factory: Callable[..., GalleryQueue], fake_store: FakeDBStore
) -> None:
    source = tmp_path / "old.csv"
    claim = tmp_path / ".old.csv.claim-0001"
    source.write_text(
        "gid,url\n123,https://exhentai.org/g/123/bbbbbbbbbb/\n456,\n", encoding="utf-8"
    )
    claim.write_text(
        "gid,url\n123,https://exhentai.org/g/123/aaaaaaaaaa/\n", encoding="utf-8"
    )
    originals = {path: path.read_bytes() for path in (source, claim)}
    inbox = tmp_path / "download-inbox"
    preview = migrate(source, inbox)
    assert preview.returncode == 0, preview.stderr
    assert json.loads(preview.stdout)["rows"] == 3
    assert not inbox.exists()
    applied = migrate(source, inbox, "--writers-stopped", "--apply")
    assert applied.returncode == 0, applied.stderr
    assert json.loads(applied.stdout)["applied"] is True
    assert {path: path.read_bytes() for path in originals} == originals
    repeated = migrate(source, inbox, "--writers-stopped", "--apply")
    assert repeated.returncode != 0
    assert "must not already exist" in repeated.stderr
    queue_factory(inbox)
    assert set(fake_store.download_requests) == {123, 456}
    assert fake_store.download_requests[123].url.endswith("/bbbbbbbbbb/")


def test_apply_requires_stopped_writer_confirmation(tmp_path: Path) -> None:
    source = tmp_path / "old.csv"
    source.write_text("gid,url\n123,\n", encoding="utf-8")
    inbox = tmp_path / "download-inbox"
    result = migrate(source, inbox, "--apply")
    assert result.returncode != 0
    assert "--writers-stopped" in result.stderr
    assert not inbox.exists()


def test_recovers_claim_when_old_consumer_exited_before_recreating_source(
    tmp_path: Path, queue_factory: Callable[..., GalleryQueue], fake_store: FakeDBStore
) -> None:
    source = tmp_path / "old.csv"
    claim = tmp_path / ".old.csv.claim-0001"
    claim.write_text("gid,url\n123,\n", encoding="utf-8")
    inbox = tmp_path / "download-inbox"
    result = migrate(source, inbox, "--writers-stopped", "--apply")
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["source_files"] == 1
    assert not source.exists()
    assert claim.read_text(encoding="utf-8") == "gid,url\n123,\n"
    queue_factory(inbox)
    assert set(fake_store.download_requests) == {123}


def test_absent_source_and_claims_fail_without_creating_inbox(tmp_path: Path) -> None:
    inbox = tmp_path / "download-inbox"
    result = migrate(tmp_path / "missing.csv", inbox, "--writers-stopped", "--apply")
    assert result.returncode != 0
    assert "No source CSV or recoverable claims" in result.stderr
    assert not inbox.exists()


@pytest.mark.parametrize("invalid", ["invalid,\n", '123,"unterminated\n'])
def test_malformed_claim_does_not_create_partial_inbox(
    tmp_path: Path, invalid: str
) -> None:
    source = tmp_path / "old.csv"
    source.write_text("gid,url\n123,\n", encoding="utf-8")
    claim = tmp_path / ".old.csv.claim-0001"
    claim.write_text(f"gid,url\n{invalid}", encoding="utf-8")
    inbox = tmp_path / "download-inbox"
    result = migrate(source, inbox, "--writers-stopped", "--apply")
    assert result.returncode != 0
    assert "migration failed" in result.stderr
    assert not inbox.exists()
    assert claim.read_text(encoding="utf-8") == f"gid,url\n{invalid}"
