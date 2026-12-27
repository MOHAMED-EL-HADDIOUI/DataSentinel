from __future__ import annotations

import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def _root_version() -> str:
    data = tomllib.loads((ROOT / "pyproject.toml").read_text())
    return str(data["project"]["version"])


def test_application_and_sdk_versions_match_workspace_version() -> None:
    import datasentinel
    import datasentinel_api.version as api_version

    version = _root_version()
    assert datasentinel.__version__ == version
    assert version == api_version.APP_VERSION


def test_check_versions_script_passes_and_rejects_wrong_tag() -> None:
    version = _root_version()
    ok = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "check_versions.py"), "--tag", f"v{version}"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert ok.returncode == 0, ok.stderr
    assert f"passed: {version}" in ok.stdout

    bad = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "check_versions.py"), "--tag", "v9.9.9"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert bad.returncode == 1
    assert "release tag 'v9.9.9' != expected" in bad.stderr


@pytest.mark.parametrize(
    "relative",
    ["apps/api/pyproject.toml", "packages/sdk/pyproject.toml", "apps/web/package.json"],
)
def test_release_manifests_exist(relative: str) -> None:
    assert (ROOT / relative).is_file()
