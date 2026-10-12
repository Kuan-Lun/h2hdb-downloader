"""Normalize gallery identities before they enter the provider-neutral Core."""

from dataclasses import dataclass

from h2h_galleryinfo_parser import GalleryURLParser


@dataclass(frozen=True, slots=True)
class ManualDownloadRequest:
    """One parsed CSV request, before h2hdb assigns its durable token."""

    gid: int
    url: str


def validate_request_identity(gid: int, url: str) -> int:
    """Validate the provider-specific URL before it crosses into neutral core."""

    if gid <= 0:
        raise ValueError("Gallery GID must be greater than zero.")
    if not url:
        return gid
    parsed_gid = GalleryURLParser(url).gid
    if parsed_gid != gid:
        raise ValueError(f"Gallery GID {gid} does not match URL GID {parsed_gid}.")
    return gid


def normalize_manual_request(gid: int | None, url: str) -> ManualDownloadRequest:
    """Validate a producer row and resolve URL-only gallery identities."""
    if gid is not None and (not isinstance(gid, int) or isinstance(gid, bool)):
        raise ValueError("Gallery GID must be an integer or None.")
    if not isinstance(url, str):
        raise ValueError("Gallery URL must be a string.")
    normalized_gid = GalleryURLParser(url).gid if gid is None else gid
    return ManualDownloadRequest(validate_request_identity(normalized_gid, url), url)


def parse_todownload_csv_rows(rows: list[list[str]]) -> list[ManualDownloadRequest]:
    """Parse data rows (header already excluded) into queue entries.

    A blank gid column means "derive the gid from the URL". URL parsing belongs
    to this downloader adapter; the core facade only receives normalized
    positive gids.
    """
    entries = []
    for row in rows:
        if len(row) != 2:
            raise ValueError("Download CSV rows must contain exactly gid and url.")
        gid = None if row[0] == "" else int(row[0])
        entries.append(normalize_manual_request(gid, row[1]))
    return entries
