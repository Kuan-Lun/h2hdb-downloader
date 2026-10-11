"""Regression coverage for dependency conflicts hidden by --no-deps smoke installs."""

from __future__ import annotations

import importlib
import sys
import tomllib
from collections.abc import Callable, Iterable
from importlib.metadata import Distribution, version
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

import pytest
from packaging.requirements import Requirement

_REPOSITORY = Path(__file__).parents[1]
_Check = Callable[[Iterable[str]], None]


def _check() -> _Check:
    sys.path.insert(0, str(_REPOSITORY / "scripts"))
    shared = importlib.import_module("_shared.h2h_dev_tools.distribution_check")

    def check(requirements: Iterable[str]) -> None:
        with TemporaryDirectory() as directory:
            path = Path(directory)
            (path / "METADATA").write_text(
                "Metadata-Version: 2.4\nName: candidate\nVersion: 0.1.0\n"
                + "".join(f"Requires-Dist: {item}\n" for item in requirements)
            )
            shared.check_runtime_requirements(Distribution.at(path), prereleases=True)

    return check


def test_current_manifest_accepts_the_installed_core_cohort() -> None:
    manifest = tomllib.loads((_REPOSITORY / "pyproject.toml").read_text())
    dependencies = manifest["project"]["dependencies"]
    core = next(
        Requirement(item) for item in dependencies if Requirement(item).name == "h2hdb"
    )
    assert "0.39.0" not in core.specifier
    assert "0.40.0" not in core.specifier
    assert "0.41.0" not in core.specifier
    assert "0.41.1" not in core.specifier
    assert "0.41.2" not in core.specifier
    assert "0.42.2" not in core.specifier
    assert "0.43.0" in core.specifier
    assert "0.43.1" in core.specifier
    assert "0.44.0" in core.specifier
    assert "0.44.1" in core.specifier
    assert "0.45.0" in core.specifier
    assert "0.45.1" in core.specifier
    assert "0.46.0" not in core.specifier
    assert version("h2hdb") in core.specifier
    _check()(dependencies)


@pytest.mark.parametrize(
    ("installed_core", "previous_requirement"),
    [
        ("0.36.0", "h2hdb>=0.35.0,<0.36.0"),
        ("0.37.0", "h2hdb>=0.36.0,<0.37.0"),
        ("0.38.0", "h2hdb>=0.36.0,<0.38.0"),
        ("0.39.0", "h2hdb>=0.36.0,<0.39.0"),
        ("0.41.1", "h2hdb>=0.39.0,<0.40.0"),
        ("0.42.0", "h2hdb>=0.41.1,<0.42.0"),
        ("0.43.0", "h2hdb>=0.41.1,<0.43.0"),
        ("0.44.0", "h2hdb>=0.43.0,<0.44.0"),
        ("0.45.0", "h2hdb>=0.43.0,<0.45.0"),
    ],
)
def test_smoke_rejects_the_previous_upper_bound_with_new_core(
    monkeypatch: pytest.MonkeyPatch,
    installed_core: str,
    previous_requirement: str,
) -> None:
    _check()  # Load the shared checker before replacing its installed metadata read.
    monkeypatch.setattr(
        "_shared.h2h_dev_tools.distribution_check.distribution",
        lambda _name: SimpleNamespace(version=installed_core),
    )
    with pytest.raises(RuntimeError, match="does not satisfy") as error:
        _check()((previous_requirement,))
    assert str(Requirement(previous_requirement)) in str(error.value)
    assert f"h2hdb=={installed_core}" in str(error.value)


def test_smoke_rejects_missing_runtime_dependency_and_ignores_inactive_dev_extra() -> (
    None
):
    missing = "h2hdb-downloader-missing-dependency-probe>=1"
    _check()((f'{missing}; extra == "dev"',))
    with pytest.raises(RuntimeError, match="package is missing"):
        _check()((missing,))
