"""Verify the installed wheel and every active direct runtime requirement."""

from __future__ import annotations

import runpy
import sys
import tempfile
from importlib.metadata import distribution
from pathlib import Path

# Isolated execution loads only verified tool sources, not repository runtime.
sys.path.insert(0, str(Path(__file__).resolve().parent))
shared = Path(__file__).resolve().parent / "_shared/h2h_dev_tools"
runpy.run_path(str(shared / "source_loader.py"))["load_package"](
    shared, "_shared.h2h_dev_tools"
)

from _shared.h2h_dev_tools.distribution_check import (  # noqa: E402 - verify snapshot source first.
    check_runtime_requirements,
    check_wheel_origin,
)


def main() -> None:
    from h2hdb_downloader import (
        Downloader,
        DownloadTurnLostError,
        TagCascadePolicy,
        publish_download_requests,
    )

    check_wheel_origin("h2hdb-downloader", "h2hdb_downloader", local=True)
    check_runtime_requirements(distribution("h2hdb-downloader"), prereleases=True)
    if not all(
        callable(item)
        for item in (
            DownloadTurnLostError,
            Downloader,
            TagCascadePolicy,
            publish_download_requests,
        )
    ):
        raise RuntimeError("Downloader public exports are missing")
    with tempfile.TemporaryDirectory(prefix="downloader-wheel-inbox-") as directory:
        batch = publish_download_requests(directory, [(42, "")])
        if (batch / "requests.csv").read_text(encoding="utf-8") != "gid,url\n42,\n":
            raise RuntimeError(
                "Downloader wheel publisher failed to seal its CSV batch"
            )
    print("Installed downloader wheel runtime requirements and public exports verified")


if __name__ == "__main__":
    main()
