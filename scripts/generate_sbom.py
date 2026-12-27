"""Generate a CycloneDX 1.5 SBOM for the installed Python runtime dependencies.

Usage: uv run python scripts/generate_sbom.py --output docs/operations/sbom-python.json
"""

from __future__ import annotations

import argparse
import importlib.metadata as md
import json
from datetime import UTC, datetime
from pathlib import Path

COLLECT_EXTRA = {"dev", "docs", "test", "tests", "typing", "mypy", "pyright"}


def _license_of(meta: md.PackageMetadata) -> list[str]:
    licenses: list[str] = []
    expression = meta.get("License-Expression")
    if expression:
        licenses.append(str(expression))
    else:
        raw = meta.get("License")
        if raw and len(str(raw)) < 120 and "\n" not in str(raw):
            licenses.append(str(raw).strip())
    for classifier in meta.get_all("Classifier") or []:
        if classifier.startswith("License ::"):
            value = classifier.split("::")[-1].strip()
            if value and value not in licenses:
                licenses.append(value)
    return licenses[:5] or ["UNKNOWN"]


def build_sbom() -> dict[str, object]:
    components = []
    for dist in md.distributions():
        name = dist.metadata.get("Name") or ""
        if not name or name.lower().startswith("datasentinel"):
            continue
        version = dist.version or "0"
        licenses = _license_of(dist.metadata)
        components.append(
            {
                "type": "library",
                "bom-ref": f"pkg:pypi/{name.lower().replace('_', '-')}@{version}",
                "name": name,
                "version": version,
                "purl": f"pkg:pypi/{name.lower().replace('_', '-')}@{version}",
                "licenses": [{"license": {"name": lic}} for lic in licenses],
            }
        )
    components.sort(key=lambda c: (str(c["name"]).lower(), str(c["version"])))
    return {
        "bomFormat": "CycloneDX",
        "specVersion": "1.5",
        "version": 1,
        "metadata": {
            "timestamp": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "tools": [{"name": "datasentinel-generate-sbom", "version": "0.1.0"}],
            "component": {
                "type": "application",
                "name": "datasentinel",
                "version": "0.1.0",
            },
        },
        "components": components,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", default="docs/operations/sbom-python.json")
    args = parser.parse_args()
    sbom = build_sbom()
    out = Path(args.output)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(sbom, indent=2) + "\n")
    print(f"Wrote CycloneDX SBOM with {len(sbom['components'])} components to {out}")  # type: ignore[arg-type]


if __name__ == "__main__":
    main()
