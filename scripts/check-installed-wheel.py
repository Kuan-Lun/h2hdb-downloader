"""Verify the installed wheel and every active direct runtime requirement."""

from __future__ import annotations

import sys
from importlib.metadata import distribution
from pathlib import Path

# Isolated smoke execution imports only tool sources, never repository runtime src.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _shared.h2h_dev_tools.distribution_check import (
    check_runtime_requirements,
    check_wheel_origin,
)


def main() -> None:
    from h2hdb_downloader import Downloader, DownloadTurnLostError, TagCascadePolicy

    check_wheel_origin("h2hdb-downloader", "h2hdb_downloader", local=True)
    check_runtime_requirements(distribution("h2hdb-downloader"), prereleases=True)
    if not all(
        callable(item) for item in (DownloadTurnLostError, Downloader, TagCascadePolicy)
    ):
        raise RuntimeError("Downloader public exports are missing")
    print("Installed downloader wheel runtime requirements and public exports verified")


if __name__ == "__main__":
    main()
