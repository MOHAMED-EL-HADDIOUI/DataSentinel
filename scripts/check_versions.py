"""Verify workspace version consistency and optional release tag alignment.

Usage:
  python scripts/check_versions.py
  python scripts/check_versions.py --tag v0.1.0
"""

from __future__ import annotations

import argparse
import json
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _pyproject_version(path: Path) -> str | None:
    data = tomllib.loads(path.read_text())
    project = data.get("project")
    if isinstance(project, dict):
        version = project.get("version")
        return str(version) if version is not None else None
    return None


def _workspace_pyprojects() -> list[Path]:
    paths: set[Path] = set()
    for pattern in (
        "apps/*/pyproject.toml",
        "packages/*/pyproject.toml",
        "packages/*/*/pyproject.toml",
    ):
        for path in ROOT.glob(pattern):
            if path.is_file():
                paths.add(path)
    return sorted(paths)


def collect_mismatches(root_version: str) -> list[str]:
    issues: list[str] = []
    for path in _workspace_pyprojects():
        version = _pyproject_version(path)
        if version != root_version:
            issues.append(f"{path.relative_to(ROOT)}: version {version!r} != {root_version!r}")
    web_package = ROOT / "apps" / "web" / "package.json"
    if web_package.is_file():
        web_version = json.loads(web_package.read_text()).get("version")
        if web_version != root_version:
            issues.append(f"apps/web/package.json: version {web_version!r} != {root_version!r}")
    openapi = ROOT / "apps" / "web" / "lib" / "api" / "openapi.json"
    if openapi.is_file():
        api_version = json.loads(openapi.read_text()).get("info", {}).get("version")
        if api_version != root_version:
            issues.append(
                f"apps/web/lib/api/openapi.json info.version {api_version!r} != {root_version!r} "
                "(run scripts/export_openapi.py)"
            )
    changelog = ROOT / "CHANGELOG.md"
    if changelog.is_file() and f"## [{root_version}]" not in changelog.read_text():
        issues.append(f"CHANGELOG.md has no '## [{root_version}]' section")
    return issues


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tag", help="Release tag to compare against (for example v0.1.0)")
    args = parser.parse_args()
    root_pyproject = ROOT / "pyproject.toml"
    root_version = _pyproject_version(root_pyproject)
    if not root_version:
        print("Could not read [project].version from root pyproject.toml", file=sys.stderr)
        return 1
    issues = collect_mismatches(root_version)
    if args.tag is not None and args.tag != f"v{root_version}":
        issues.append(f"release tag {args.tag!r} != expected 'v{root_version}'")
    if issues:
        print(f"Version check failed (root version {root_version}):", file=sys.stderr)
        for issue in issues:
            print(f"  - {issue}", file=sys.stderr)
        return 1
    tag_note = f" (tag {args.tag})" if args.tag else ""
    print(f"Version consistency check passed: {root_version}{tag_note}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
