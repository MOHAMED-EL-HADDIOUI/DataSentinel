"""Audit installed Python dependency licenses for strong copyleft licences.

Usage: uv run python scripts/license_audit.py
Exits 1 if a dependency is licensed under GPL/AGPL (non-LGPL) so releases get reviewed.
"""

from __future__ import annotations

import importlib.metadata as md
import re
import sys

STRONG_COPYLEFT = re.compile(
    r"\b(?:A?GPL(?:-?\d|v\d)?|GNU (?:Affero )?General Public License)\b", re.I
)


def _licenses(meta: md.PackageMetadata) -> list[str]:
    found: list[str] = []
    expression = meta.get("License-Expression")
    if expression:
        found.append(str(expression))
    else:
        raw = meta.get("License")
        if raw and "\n" not in str(raw) and len(str(raw)) < 120:
            found.append(str(raw).strip())
    for classifier in meta.get_all("Classifier") or []:
        if classifier.startswith("License ::"):
            found.append(classifier.split("::")[-1].strip())
    return [item for item in found if item]


def main() -> int:
    flagged: list[tuple[str, str, str]] = []
    unknown: list[tuple[str, str]] = []
    seen: set[str] = set()
    count = 0
    for dist in md.distributions():
        name = dist.metadata.get("Name") or ""
        key = name.lower().replace("_", "-")
        if not name or key in seen or key.startswith("datasentinel"):
            continue
        seen.add(key)
        count += 1
        licenses = _licenses(dist.metadata)
        if not licenses or licenses == ["UNKNOWN"]:
            unknown.append((name, dist.version or "?"))
            continue
        for lic in licenses:
            if "lesser" in lic.lower() or "lgpl" in lic.lower():
                continue
            if STRONG_COPYLEFT.search(lic):
                flagged.append((name, dist.version or "?", lic))
                break
    print(f"License audit inspected {count} Python distributions.")
    if unknown:
        print(f"  {len(unknown)} package(s) report no licence metadata (manual review advised):")
        for name, version in sorted(unknown)[:15]:
            print(f"    - {name} {version}")
    if flagged:
        print(f"  STRONG COPYLEFT licences found in {len(flagged)} package(s):")
        for name, version, lic in sorted(flagged):
            print(f"    - {name} {version}: {lic}")
        return 1
    print("  No GPL/AGPL dependencies detected among installed packages.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
