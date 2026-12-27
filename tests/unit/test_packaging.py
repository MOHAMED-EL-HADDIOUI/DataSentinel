from __future__ import annotations

import tomllib
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]


def _workspace_packages() -> list[tuple[Path, Path]]:
    root = tomllib.loads((ROOT / "pyproject.toml").read_text())
    members = root["tool"]["uv"]["workspace"]["members"]
    packages: list[tuple[Path, Path]] = []
    for member in members:
        member_dir = ROOT / member
        project = tomllib.loads((member_dir / "pyproject.toml").read_text())
        wheel = project.get("tool", {}).get("hatch", {}).get("build", {}).get("targets", {})
        for package_name in wheel.get("wheel", {}).get("packages", []):
            packages.append((member_dir, member_dir / package_name))
    return packages


def test_every_workspace_package_ships_pep561_marker() -> None:
    packages = _workspace_packages()
    assert len(packages) == 25
    missing_init = [str(pkg) for _member, pkg in packages if not (pkg / "__init__.py").is_file()]
    missing_typed = [str(pkg) for _member, pkg in packages if not (pkg / "py.typed").is_file()]
    assert missing_init == []
    assert missing_typed == []
