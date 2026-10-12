import os
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING, cast

import pytest
from h2hdb import DownloadIngestUnavailableError, VNextDownloadQueueFacade

from h2hdb_downloader import publish_download_requests
from h2hdb_downloader._queue import GalleryQueue
from tests.conftest import fake_request, fake_turn

if TYPE_CHECKING:
    from .conftest import FakeDBStore, FakeFacade


def test_creates_inbox_if_missing(
    queue_factory: Callable[..., GalleryQueue], tmp_path: Path
) -> None:
    path = tmp_path / "download-inbox"
    queue_factory(path)
    assert path.is_dir()
    assert list(path.iterdir()) == []


def test_published_rows_are_absorbed_and_batch_removed(
    queue_factory: Callable[..., GalleryQueue], fake_store: FakeDBStore, tmp_path: Path
) -> None:
    inbox = tmp_path / "download-inbox"
    batch = publish_download_requests(
        inbox, [(None, "https://exhentai.org/g/123/abcdef0123/"), (456, "")]
    )
    queue_factory(inbox)
    assert {
        gid: request.url for gid, request in fake_store.download_requests.items()
    } == {123: "https://exhentai.org/g/123/abcdef0123/", 456: ""}
    assert not batch.exists()


def test_download_requests_absorbs_batches_published_after_construction(
    queue_factory: Callable[..., GalleryQueue], fake_store: FakeDBStore, tmp_path: Path
) -> None:
    inbox = tmp_path / "download-inbox"
    queue = queue_factory(inbox)
    publish_download_requests(inbox, [(789, "")])
    assert [request.gid for request in queue.download_requests()] == [789]
    assert 789 in fake_store.download_requests


def test_database_failure_preserves_complete_batch_for_next_startup(
    queue_factory: Callable[..., GalleryQueue], fake_store: FakeDBStore, tmp_path: Path
) -> None:
    inbox = tmp_path / "download-inbox"
    batch = publish_download_requests(inbox, [(123, "")])
    fake_store.request_download_error = RuntimeError("database unavailable")
    with pytest.raises(RuntimeError, match="database unavailable"):
        queue_factory(inbox)
    assert (batch / "requests.csv").is_file()
    assert fake_store.download_requests == {}
    fake_store.request_download_error = None
    queue_factory(inbox)
    assert set(fake_store.download_requests) == {123}
    assert not batch.exists()


def test_delayed_producer_never_exposes_open_file_to_consumer(
    queue_factory: Callable[..., GalleryQueue],
    fake_store: FakeDBStore,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    inbox = tmp_path / "download-inbox"
    queue = queue_factory(inbox)
    original_fsync = os.fsync
    original_rename = Path.rename
    writer_descriptor: int | None = None

    def fsync(descriptor: int) -> None:
        nonlocal writer_descriptor
        writer_descriptor = descriptor
        original_fsync(descriptor)

    def rename(source: Path, target: str | os.PathLike[str]) -> Path:
        assert writer_descriptor is not None
        with pytest.raises(OSError):
            os.fstat(writer_descriptor)  # The publisher closed it before publishing.
        return original_rename(source, target)

    def delayed_rows() -> Iterator[tuple[int | None, str]]:
        yield (123, "")
        # The producer still owns an open CSV and has not written its last row.
        assert len(list(inbox.glob(".publishing-*/requests.csv"))) == 1
        assert queue.download_requests() == []
        yield (456, "")

    monkeypatch.setattr(os, "fsync", fsync)
    monkeypatch.setattr(Path, "rename", rename)
    batch = publish_download_requests(inbox, delayed_rows())
    assert set(fake_store.download_requests) == set()
    assert {request.gid for request in queue.download_requests()} == {123, 456}
    assert not batch.exists()


def test_failed_publication_does_not_expose_partial_rows(
    queue_factory: Callable[..., GalleryQueue],
    tmp_path: Path,
) -> None:
    inbox = tmp_path / "download-inbox"
    queue = queue_factory(inbox)
    with pytest.raises(ValueError):
        publish_download_requests(inbox, [(123, ""), (0, "")])
    assert queue.download_requests() == []
    assert list(inbox.iterdir()) == []


def test_partial_database_failure_replays_the_whole_batch(
    queue_factory: Callable[..., GalleryQueue], fake_store: FakeDBStore, tmp_path: Path
) -> None:
    inbox = tmp_path / "download-inbox"
    batch = publish_download_requests(inbox, [(123, ""), (456, "")])

    def fail_second_request() -> None:
        if 123 in fake_store.download_requests:
            raise RuntimeError("second request failed")

    fake_store.request_download_observer = fail_second_request
    with pytest.raises(RuntimeError, match="second request failed"):
        queue_factory(inbox)
    assert set(fake_store.download_requests) == {123}
    assert (batch / "requests.csv").is_file()
    fake_store.request_download_observer = None
    queue_factory(inbox)
    assert set(fake_store.download_requests) == {123, 456}
    assert not batch.exists()


def test_restart_removes_only_empty_completed_batch(
    queue_factory: Callable[..., GalleryQueue], tmp_path: Path
) -> None:
    inbox = tmp_path / "download-inbox"
    empty = inbox / "batch-completed"
    empty.mkdir(parents=True)
    staging = inbox / ".publishing-interrupted"
    staging.mkdir()
    (staging / "requests.csv").write_text("gid,url\n123,\n", encoding="utf-8")
    assert queue_factory(inbox).download_requests() == []
    assert not empty.exists()
    assert staging.is_dir()


def test_batch_validation_precedes_any_database_mutation(
    queue_factory: Callable[..., GalleryQueue],
    fake_store: FakeDBStore,
    tmp_path: Path,
) -> None:
    inbox = tmp_path / "download-inbox"
    batch = publish_download_requests(inbox, [(123, "")])
    # Synthetic corrupt input models disk damage, not an allowed producer API.
    (batch / "requests.csv").write_text("gid,url\n123,\ninvalid,\n", encoding="utf-8")
    with pytest.raises(ValueError):
        queue_factory(inbox)
    assert fake_store.download_requests == {}
    assert batch.is_dir()


def test_earlier_batches_are_replayed_before_later_batches(
    queue_factory: Callable[..., GalleryQueue],
    fake_store: FakeDBStore,
    tmp_path: Path,
) -> None:
    inbox = tmp_path / "download-inbox"
    publish_download_requests(inbox, [(123, "https://exhentai.org/g/123/aaaaaaaaaa/")])
    publish_download_requests(inbox, [(123, "https://exhentai.org/g/123/bbbbbbbbbb/")])
    queue_factory(inbox)
    assert (
        fake_store.download_requests[123].url
        == "https://exhentai.org/g/123/bbbbbbbbbb/"
    )
    assert list(inbox.iterdir()) == []


def test_legacy_mutable_file_is_rejected_without_consuming_it(
    queue_factory: Callable[..., GalleryQueue],
    fake_store: FakeDBStore,
    tmp_path: Path,
) -> None:
    path = tmp_path / "todownload_gids.csv"
    path.write_text("gid,url\n123,\n", encoding="utf-8")
    with path.open("a", encoding="utf-8") as old_writer:
        with pytest.raises(FileExistsError):
            queue_factory(path)
        old_writer.write("456,\n")
    assert path.read_text(encoding="utf-8") == "gid,url\n123,\n456,\n"
    assert fake_store.download_requests == {}


def test_inbox_rejects_unpublished_csv_instead_of_silently_ignoring_it(
    queue_factory: Callable[..., GalleryQueue], tmp_path: Path
) -> None:
    inbox = tmp_path / "download-inbox"
    inbox.mkdir()
    misplaced = inbox / "old.csv"
    misplaced.write_text("gid,url\n123,\n", encoding="utf-8")
    with pytest.raises(ValueError, match="publish_download_requests"):
        queue_factory(inbox)
    assert misplaced.read_text(encoding="utf-8") == "gid,url\n123,\n"


def test_durable_request_survives_construction_and_is_read_live(
    queue_factory: Callable[..., GalleryQueue], fake_store: FakeDBStore
) -> None:
    request = fake_request(1, "https://exhentai.org/g/1/abcdef0123/", "existing-token")
    fake_store.download_requests = {1: request}

    queue = queue_factory()

    assert queue.download_requests() == [request]


def test_request_download_returns_token_and_completion_is_conditional(
    queue_factory: Callable[..., GalleryQueue], fake_store: FakeDBStore
) -> None:
    queue = queue_factory()
    first = queue.request_download(1, "https://exhentai.org/g/1/abcdef0123/")
    second = queue.request_download(1)

    assert first.request_token != second.request_token
    assert second.url == first.url

    queue.complete_download_request(first)
    assert fake_store.download_requests[1] == second

    queue.complete_download_request(second)
    assert fake_store.download_requests == {}


def test_request_methods_reject_mismatched_gid_and_url_before_core(
    queue_factory: Callable[..., GalleryQueue], fake_store: FakeDBStore
) -> None:
    queue = queue_factory()

    with pytest.raises(ValueError, match="42 does not match URL GID 1"):
        queue.request_download(42, "https://exhentai.org/g/1/abcdef0123/")
    with pytest.raises(ValueError, match="42 does not match URL GID 1"):
        queue.ensure_download_request(42, "https://exhentai.org/g/1/abcdef0123/")

    assert fake_store.download_requests == {}


def test_ensure_download_request_preserves_an_existing_token(
    queue_factory: Callable[..., GalleryQueue], fake_store: FakeDBStore
) -> None:
    queue = queue_factory()
    existing = queue.request_download(
        1,
        "https://exhentai.org/g/1/abcdef0123/",
    )

    preserved = queue.ensure_download_request(
        1,
        "https://exhentai.org/g/1/abcdef0124/",
    )
    created = queue.ensure_download_request(
        2,
        "https://exhentai.org/g/2/abcdef0123/",
    )

    assert not preserved.created
    assert preserved.request == existing
    assert fake_store.download_requests[1] == existing
    assert created.created
    assert created.request == fake_store.download_requests[2]


def test_queue_delegates_request_lifecycle_to_facade(
    queue_factory: Callable[..., GalleryQueue], fake_store: FakeDBStore
) -> None:
    queue = queue_factory()

    request = queue.request_download(1)
    queue.complete_download_request(request)

    assert fake_store.download_requests == {}


def test_download_turn_operations_delegate_to_facade(
    queue_factory: Callable[..., GalleryQueue], fake_store: FakeDBStore
) -> None:
    queue = queue_factory()

    turn = queue.claim_download_turn(lease_seconds=300)

    renewed = queue.renew_download_turn(turn, lease_seconds=300)
    assert renewed.lease_expires_at > turn.lease_expires_at
    handoff = queue.handoff_download_turn(renewed)
    assert queue.is_download_handoff_complete(handoff)
    assert fake_store.claim_download_turn_calls == [300_000_000]
    assert fake_store.renew_download_turn_calls == [(turn, 300_000_000)]
    assert fake_store.gallery_ingest_state_reads == 1


def test_download_turn_handoff_is_idempotent(
    queue_factory: Callable[..., GalleryQueue],
    fake_store: FakeDBStore,
) -> None:
    queue = queue_factory()
    turn = queue.claim_download_turn(lease_seconds=300)
    first = queue.handoff_download_turn(turn)
    second = queue.handoff_download_turn(turn)

    assert second == first


def test_finish_download_turn_atomically_hands_off_and_completes_exact_request(
    queue_factory: Callable[..., GalleryQueue],
    fake_store: FakeDBStore,
) -> None:
    queue = queue_factory()
    request = queue.request_download(1)
    turn = queue.claim_download_turn(lease_seconds=300)
    handoff = queue.finish_download_turn(turn, request)

    assert fake_store.download_requests == {}
    assert handoff.download_generation == turn.generation
    assert queue.is_download_handoff_complete(handoff)


def test_requests_can_settle_inside_a_live_turn_before_one_batch_handoff(
    queue_factory: Callable[..., GalleryQueue],
    fake_store: FakeDBStore,
) -> None:
    queue = queue_factory()
    completed_request = queue.request_download(1)
    missing_request = queue.request_download(404)
    turn = queue.claim_download_turn(lease_seconds=300)
    assert queue.complete_download_request_in_turn(turn, completed_request)
    assert queue.complete_missing_download_request_in_turn(
        turn,
        missing_request,
        404,
    )

    assert fake_store.download_requests == {}
    assert fake_store.removed_gids == {404}
    assert fake_store.handed_off_turn is None
    assert fake_store.active_download_turn == turn

    queue.handoff_download_turn(turn)
    assert fake_store.completed_ingest_generation == turn.generation


def test_stale_download_turn_cannot_renew_or_handoff(
    queue_factory: Callable[..., GalleryQueue],
    fake_store: FakeDBStore,
) -> None:
    queue = queue_factory()
    stale_turn = fake_turn(99, "stale")
    request = queue.request_download(1)

    with pytest.raises(DownloadIngestUnavailableError):
        queue.renew_download_turn(stale_turn, lease_seconds=300)
    with pytest.raises(DownloadIngestUnavailableError):
        queue.handoff_download_turn(stale_turn)
    with pytest.raises(DownloadIngestUnavailableError):
        queue.finish_download_turn(stale_turn, request)
    assert fake_store.download_requests == {1: request}


def test_request_identity_uses_gid_and_token_not_mutable_url(
    queue_factory: Callable[..., GalleryQueue], fake_store: FakeDBStore
) -> None:
    queue = queue_factory()
    request = queue.request_download(1, "https://exhentai.org/g/1/abcdef0123/")
    fake_store.download_requests[1] = fake_request(
        gid=1,
        url="https://e-hentai.org/g/1/abcdef0123/",
        token=request.request_token,
    )

    assert queue.is_current(request)
    queue.complete_download_request(request)
    assert fake_store.download_requests == {}


def test_should_attempt_reads_database_state_live(
    queue_factory: Callable[..., GalleryQueue], fake_store: FakeDBStore
) -> None:
    queue = queue_factory()
    assert queue.should_attempt(1)

    fake_store.gids.add(1)
    assert not queue.should_attempt(1)

    fake_store.pending_download_gids.append(1)
    assert queue.should_attempt(1)

    fake_store.pending_download_gids.clear()
    queue.request_download(1)
    assert queue.should_attempt(1)


def test_pending_redownload_gids_reads_database_state_live(
    queue_factory: Callable[..., GalleryQueue], fake_store: FakeDBStore
) -> None:
    queue = queue_factory()
    assert queue.pending_redownload_gids() == []

    fake_store.pending_download_gids.append(1)
    assert queue.pending_redownload_gids() == [1]


def test_csv_inbox_none_disables_manual_queue_without_touching_filesystem(
    fake_facade: FakeFacade, tmp_path: Path
) -> None:
    queue = GalleryQueue(
        facade=cast(VNextDownloadQueueFacade, fake_facade),
        csv_inbox=None,
    )

    assert queue.download_requests() == []
    assert list(tmp_path.iterdir()) == []

    request = queue.request_download(1, "https://exhentai.org/g/1/abcdef0123/")
    assert queue.download_requests() == [request]


def test_skip_and_success_update_wocount(
    queue_factory: Callable[..., GalleryQueue],
) -> None:
    queue = queue_factory()
    queue.wocount = 5

    queue.note_skip()
    assert queue.wocount == 6

    queue.note_download_success()
    assert queue.wocount == 0
