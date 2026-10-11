#!/usr/bin/env python3
"""Convert a stopped mutable CSV queue into a new immutable batch inbox."""

import argparse
import csv
import json
import shutil
import tempfile
from pathlib import Path

from h2hdb_downloader import publish_download_requests
from h2hdb_downloader._csv_inbox import read_download_csv


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--inbox", type=Path, required=True)
    parser.add_argument("--writers-stopped", action="store_true")
    parser.add_argument("--apply", action="store_true", help="Create the new inbox")
    args = parser.parse_args()
    source: Path = args.source.absolute()
    inbox: Path = args.inbox.absolute()
    try:
        if args.apply and not args.writers_stopped:
            raise ValueError(
                "Stop all old CSV writers and consumers; pass --writers-stopped."
            )
        if inbox.exists() or inbox.is_symlink():
            raise ValueError("The new inbox must not already exist.")
        claims = sorted(
            (
                path
                for path in source.parent.iterdir()
                if path.name.startswith(f".{source.name}.claim-")
            ),
            key=lambda path: (path.stat().st_mtime_ns, path.name),
        )
        # The old consumer can exit between renaming the queue into a claim and
        # recreating the source path. Those claims are still recoverable input.
        paths = list(claims)
        if source.exists() or source.is_symlink():
            paths.append(source)
        if not paths:
            raise ValueError("No source CSV or recoverable claims were found.")
        rows: list[tuple[int | None, str]] = []
        for path in paths:
            if path.is_symlink() or not path.is_file():
                raise ValueError("Every source CSV and claim must be a regular file.")
            rows.extend((entry.gid, entry.url) for entry in read_download_csv(path))
        if args.apply:
            # Prepare everything separately. Originals are never renamed or
            # removed, and malformed input cannot publish a partial migration.
            staging = Path(tempfile.mkdtemp(prefix=".migrate-inbox-", dir=inbox.parent))
            try:
                publish_download_requests(staging, rows)
                if inbox.exists() or inbox.is_symlink():
                    raise ValueError("The new inbox appeared during migration.")
                staging.rename(inbox)
            finally:
                if staging.exists():
                    shutil.rmtree(staging)
        print(
            json.dumps(
                {
                    "applied": args.apply,
                    "source_files": len(paths),
                    "rows": len(rows),
                    "inbox": str(inbox),
                }
            )
        )
        return 0
    except (OSError, ValueError, csv.Error) as error:
        parser.exit(2, f"CSV inbox migration failed: {error}\n")


if __name__ == "__main__":
    raise SystemExit(main())
