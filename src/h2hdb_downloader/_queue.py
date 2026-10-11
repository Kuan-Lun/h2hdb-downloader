"""Internal collaborator: durable download requests and dedup tracking.

Not part of the public API. Everything here exists to support ``Downloader``.

The underlying database tracks four independent things that this module
ties together:

- normalized durable download requests, each identified by an immutable token
  so completing an old attempt cannot erase a newer request;
- the generation-fenced download/ingest turn, including its recoverable lease;
- live h2hdb state answering whether a gid is already settled, used to skip
  redundant network calls without keeping a stale process-local cache;
- an optional immutable batch inbox that lets operators publish gids/urls
  without touching the database directly. Only fully published batches are
  absorbed, and failed imports remain replayable.
"""

import os
from pathlib import Path
from random import random

from h2hdb import (
    DownloadHandoff,
    DownloadTurn,
    EnsureDownloadRequestReceipt,
    VNextDownloadQueueFacade,
    VNextDownloadRequest,
)

from ._csv_inbox import absorb_download_requests
from ._requests import validate_request_identity

__all__: list[str] = []

_DOWNLOAD_REQUEST_PAGE_LIMIT = 1_000
_PENDING_REDOWNLOAD_PAGE_LIMIT = 256
_MICROSECONDS_PER_SECOND = 1_000_000


def random_wocount_max() -> int:
    """Pick how many consecutive skips are allowed before forcing a re-verify download."""
    return int(19 * random()) + 1


def should_attempt_download(
    *,
    is_downloaded: bool,
    is_pending: bool,
    is_requested: bool,
    wocount: int,
    wocount_max: int,
) -> bool:
    """Whether a real network download should be attempted.

    A gid is settled only when it is already downloaded and has neither a
    redownload flag nor a durable request. Settled gids are normally skipped,
    except every ``wocount_max``-th skip in a row, which forces a re-verify.
    """
    is_settled = is_downloaded and not is_pending and not is_requested
    return not is_settled or wocount > wocount_max


class GalleryQueue:
    """Mediates h2hdb's durable requests and live deduplication state."""

    def __init__(
        self,
        facade: VNextDownloadQueueFacade,
        csv_inbox: str | os.PathLike[str] | None,
    ) -> None:
        """``csv_inbox=None`` disables the manual batch inbox."""
        self._facade = facade
        self.csv_inbox = Path(csv_inbox) if csv_inbox is not None else None
        self.wocount = 0
        self.wocount_max = random_wocount_max()
        self._sync_csv_into_db()

    def _sync_csv_into_db(self) -> None:
        if self.csv_inbox is not None:
            absorb_download_requests(self.csv_inbox, self._facade.request_download)

    def request_download(self, gid: int, url: str = "") -> VNextDownloadRequest:
        return self._facade.request_download(
            validate_request_identity(gid, url),
            url,
        )

    def ensure_download_request(
        self,
        gid: int,
        url: str = "",
    ) -> EnsureDownloadRequestReceipt:
        """Create a request only when no request for ``gid`` already exists."""

        return self._facade.ensure_download_request(
            validate_request_identity(gid, url),
            url,
        )

    def complete_download_request(self, request: VNextDownloadRequest) -> bool:
        return self._facade.complete_download_request(request)

    def complete_missing_download_request(
        self,
        request: VNextDownloadRequest,
        gid: int,
    ) -> bool:
        return self._facade.complete_missing_download_request(request, gid)

    def record_gallery_found(self, *gids: int) -> None:
        self._facade.record_gallery_found(*gids)

    def request_gallery_deletion(self, gid: int) -> None:
        self._facade.request_deletion(gid)

    def is_cataloged(self, gid: int) -> bool:
        return self._facade.get_candidate_states((gid,))[gid].cataloged

    def claim_download_turn(self, *, lease_seconds: int) -> DownloadTurn:
        return self._facade.claim_download_turn(
            lease_duration_microseconds=lease_seconds * _MICROSECONDS_PER_SECOND
        )

    def renew_download_turn(
        self,
        turn: DownloadTurn,
        *,
        lease_seconds: int,
    ) -> DownloadTurn:
        return self._facade.renew_download_turn(
            turn,
            lease_duration_microseconds=lease_seconds * _MICROSECONDS_PER_SECOND,
        )

    def handoff_download_turn(self, turn: DownloadTurn) -> DownloadHandoff:
        return self._facade.handoff_download_turn(turn)

    def complete_download_request_in_turn(
        self,
        turn: DownloadTurn,
        request: VNextDownloadRequest,
    ) -> bool:
        return self._facade.complete_download_request_in_turn(turn, request)

    def complete_missing_download_request_in_turn(
        self,
        turn: DownloadTurn,
        request: VNextDownloadRequest,
        gid: int,
    ) -> bool:
        return self._facade.complete_missing_download_request_in_turn(
            turn,
            request,
            gid,
        )

    def finish_download_turn(
        self, turn: DownloadTurn, request: VNextDownloadRequest
    ) -> DownloadHandoff:
        return self._facade.finish_download_turn(turn, request)

    def finish_missing_download_turn(
        self,
        turn: DownloadTurn,
        request: VNextDownloadRequest,
        gid: int,
    ) -> DownloadHandoff:
        return self._facade.finish_missing_download_turn(turn, request, gid)

    def is_download_handoff_complete(self, handoff: DownloadHandoff) -> bool:
        return self._facade.is_download_handoff_complete(handoff)

    def is_current(self, request: VNextDownloadRequest) -> bool:
        current = self._facade.get_download_request(request.gid)
        return (
            current is not None
            and current.gid == request.gid
            and current.request_token == request.request_token
        )

    def download_requests(self) -> list[VNextDownloadRequest]:
        """Absorb manual CSV work, then collect a bounded-page live snapshot."""
        self._sync_csv_into_db()
        requests: list[VNextDownloadRequest] = []
        after_gid = 0
        while page := self._facade.list_download_requests(
            after_gid=after_gid,
            limit=_DOWNLOAD_REQUEST_PAGE_LIMIT,
        ):
            requests.extend(page)
            after_gid = page[-1].gid
        return requests

    def should_attempt(self, gid: int) -> bool:
        state = self._facade.get_candidate_states((gid,))[gid]
        return should_attempt_download(
            is_downloaded=state.cataloged,
            is_pending=state.redownload_required,
            is_requested=state.requested,
            wocount=self.wocount,
            wocount_max=self.wocount_max,
        )

    def pending_redownload_gids(self) -> list[int]:
        gids: list[int] = []
        cursor = None
        while True:
            page = self._facade.list_pending_redownloads(
                cursor=cursor,
                limit=_PENDING_REDOWNLOAD_PAGE_LIMIT,
            )
            gids.extend(page.gids)
            if page.terminal:
                return gids
            cursor = page.next_cursor
            if cursor is None:
                raise RuntimeError(
                    "nonterminal pending-redownload page omitted its cursor"
                )

    def note_skip(self) -> None:
        self.wocount += 1

    def note_download_success(self) -> None:
        self.wocount = 0
        self.wocount_max = random_wocount_max()
