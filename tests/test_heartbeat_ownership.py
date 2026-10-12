import asyncio
from collections.abc import Callable
from typing import TYPE_CHECKING

import pytest
from h2h_galleryinfo_parser import GalleryURLParser
from hbrowser import ConfirmedGalleryMissing, ProcessOwnershipError

from h2hdb_downloader.downloader import TagCascadePolicy
from tests.test_downloader import gallery

if TYPE_CHECKING:
    from h2hdb_downloader import Downloader

    from .conftest import FakeDBStore, FakeDriver


@pytest.mark.parametrize("lose_heartbeat", [False, True])
async def test_cleanup_ownership_failure_survives_cancelled_turn(
    downloader_factory: Callable[..., Downloader],
    fake_store: FakeDBStore,
    fake_driver: FakeDriver,
    lose_heartbeat: bool,
) -> None:
    started = asyncio.Event()
    failure = ProcessOwnershipError("synthetic browser cleanup remains unresolved")
    original_cause = RuntimeError("synthetic cleanup evidence unavailable")
    failure.__cause__ = original_cause

    async def operation(_gallery: GalleryURLParser) -> bool:
        started.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            raise failure from original_cause
        raise AssertionError("unreachable")

    fake_driver.download_result = operation
    fake_store.renew_download_turn_result = not lose_heartbeat
    downloader = downloader_factory(
        turn_lease_seconds=1,
        turn_heartbeat_seconds=0.001 if lose_heartbeat else 0.5,
    )
    task = asyncio.create_task(
        downloader.deep_download_by_gallery(
            gallery(1), TagCascadePolicy(filters=(), conditions=())
        )
    )
    try:
        await asyncio.wait_for(started.wait(), timeout=1)
        if not lose_heartbeat:
            task.cancel()
        with pytest.raises(ProcessOwnershipError) as caught:
            await task
        assert caught.value is failure
        assert caught.value.__cause__ is original_cause
        assert 1 in fake_store.download_requests
        assert len(fake_store.gallery_ingest_requests) == 1
        assert fake_store.finished_download_turns == []
    finally:
        if not task.done():
            task.cancel()
        await asyncio.gather(task, return_exceptions=True)


async def test_repeated_cancellation_waits_for_browser_cleanup_before_handoff(
    downloader_factory: Callable[..., Downloader],
    fake_store: FakeDBStore,
    fake_driver: FakeDriver,
) -> None:
    started = asyncio.Event()
    cleanup_started = asyncio.Event()
    release_cleanup = asyncio.Event()
    cleanup_finished = asyncio.Event()

    async def operation(_gallery: GalleryURLParser) -> bool:
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            cleanup_started.set()
            await release_cleanup.wait()
            cleanup_finished.set()
        raise AssertionError("unreachable")

    fake_driver.download_result = operation
    downloader = downloader_factory()
    task = asyncio.create_task(
        downloader.deep_download_by_gallery(
            gallery(1), TagCascadePolicy(filters=(), conditions=())
        )
    )
    try:
        await asyncio.wait_for(started.wait(), timeout=1)
        task.cancel("first cancellation")
        await asyncio.wait_for(cleanup_started.wait(), timeout=1)
        task.cancel("second cancellation")
        for _ in range(5):
            await asyncio.sleep(0)
        assert not task.done()
        assert fake_store.gallery_ingest_requests == []
        release_cleanup.set()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert cleanup_finished.is_set()
        assert 1 in fake_store.download_requests
        assert len(fake_store.gallery_ingest_requests) == 1
        assert fake_store.finished_download_turns == []
    finally:
        release_cleanup.set()
        if not task.done():
            task.cancel()
        await asyncio.gather(task, return_exceptions=True)


async def test_simultaneous_missing_result_and_heartbeat_error_keeps_root_pending(
    downloader_factory: Callable[..., Downloader],
    fake_store: FakeDBStore,
    fake_driver: FakeDriver,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    renewed = asyncio.Event()
    failure = RuntimeError("synthetic renewal database failure")

    async def lookup_after_renewal(gid: int) -> ConfirmedGalleryMissing:
        fake_driver.lookup_calls.append(gid)
        await renewed.wait()
        return ConfirmedGalleryMissing(gid, 2)

    def fail_renewal() -> None:
        # Wake the operation before heartbeat completion wakes its owner, so
        # both tasks finish in the same event-loop turn.
        renewed.set()
        raise failure

    monkeypatch.setattr(fake_driver, "lookup_gid", lookup_after_renewal)
    fake_store.renew_download_turn_observer = fail_renewal
    downloader = downloader_factory(
        turn_lease_seconds=1,
        turn_heartbeat_seconds=0.001,
    )

    with pytest.raises(RuntimeError) as caught:
        await downloader.deep_download_by_gid(
            404, TagCascadePolicy(filters=(), conditions=())
        )

    assert caught.value is failure
    assert fake_driver.lookup_calls == [404]
    assert len(fake_store.renew_download_turn_calls) == 1
    assert 404 in fake_store.download_requests
    assert 404 not in fake_store.removed_gids
    assert fake_store.finished_missing_download_turns == []
    assert fake_store.finished_download_turns == []
    assert len(fake_store.gallery_ingest_requests) == 1
