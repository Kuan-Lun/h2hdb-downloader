"""Publish closed immutable batches and replay them at least once into Core."""

import csv
import os
import shutil
import stat
import tempfile
from collections.abc import Callable, Iterable
from pathlib import Path
from time import time_ns
from uuid import uuid4

from ._requests import (
    ManualDownloadRequest,
    normalize_manual_request,
    parse_todownload_csv_rows,
)

CSV_HEADER = ["gid", "url"]
_BATCH_PREFIX = "batch-"
_BATCH_CONTENT = "requests.csv"


def read_download_csv(path: Path) -> list[ManualDownloadRequest]:
    with path.open(newline="", encoding="utf-8") as file:
        rows = list(csv.reader(file, strict=True))
    if rows and rows[0] == CSV_HEADER:
        rows = rows[1:]
    return parse_todownload_csv_rows(rows)


def publish_download_requests(
    inbox: str | os.PathLike[str], rows: Iterable[tuple[int | None, str]]
) -> Path:
    """Publish one immutable batch, returning its directory.

    A ``None`` GID is derived from its gallery URL. The publisher owns and closes
    the staging file before atomically making the batch visible. Callers must
    never append to or edit published batches. Concurrent publishers use private
    staging directories; a failed publisher never exposes a partial batch.
    Producers and consumers run as the same OS user; batch directories remain
    private to that user after publication.
    """
    directory = Path(inbox)
    directory.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=".publishing-", dir=directory))
    published = directory / f"{_BATCH_PREFIX}{time_ns():020d}-{uuid4().hex}"
    try:
        with (staging / _BATCH_CONTENT).open("x", newline="", encoding="utf-8") as file:
            writer = csv.writer(file)
            writer.writerow(CSV_HEADER)
            for gid, url in rows:
                entry = normalize_manual_request(gid, url)
                writer.writerow([entry.gid, entry.url])
            file.flush()
            os.fsync(file.fileno())
        # Rename the complete directory, not the still-open producer file.
        # An existing nonempty batch cannot be overwritten by directory rename.
        staging.rename(published)
    finally:
        if staging.exists():
            shutil.rmtree(staging)
    return published


def absorb_download_requests(
    inbox: Path, request_download: Callable[[int, str], object]
) -> None:
    """Replay complete batches; retain them on parse or database failures.

    Imports are at-least-once: a process exit after a database call but before
    batch removal can replay already imported rows. Multiple consumers can also
    replay the same batch; Core remains the durable request authority.
    """
    inbox.mkdir(parents=True, exist_ok=True)
    for batch in sorted(inbox.iterdir()):
        if batch.name.startswith(".publishing-"):
            continue
        if not batch.name.startswith(_BATCH_PREFIX):
            raise ValueError("Unexpected inbox entry; use publish_download_requests.")
        try:
            if not stat.S_ISDIR(batch.lstat().st_mode):
                raise ValueError(
                    "Published download batch must be a regular directory."
                )
            contents = list(batch.iterdir())
            if not contents:
                # A prior successful import may have exited after deleting its CSV.
                batch.rmdir()
                continue
            path = batch / _BATCH_CONTENT
            if contents != [path] or not stat.S_ISREG(path.lstat().st_mode):
                raise ValueError("Published download batch has unexpected contents.")
            entries = read_download_csv(path)
        except FileNotFoundError:
            # Another consumer can finish an already-published batch first.
            continue
        for entry in entries:
            request_download(entry.gid, entry.url)
        path.unlink(missing_ok=True)
        try:
            batch.rmdir()
        except FileNotFoundError:
            pass
