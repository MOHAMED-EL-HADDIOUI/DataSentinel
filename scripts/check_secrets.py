"""Scan tracked files for accidentally committed secrets and forbidden env files.

Usage: uv run python scripts/check_secrets.py [--root .]
Exit code 0 when clean, 1 when findings are reported.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("private-key", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA |PGP )?PRIVATE KEY-----")),
    ("aws-access-key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    (
        "github-token",
        re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{40,})\b"),
    ),
    ("slack-token", re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b")),
    ("datasentinel-api-key", re.compile(r"\bds_[A-Za-z0-9]{40}\b")),
    ("stripe-secret", re.compile(r"\bsk_live_[A-Za-z0-9]{20,}\b")),
    ("openai-key", re.compile(r"\bsk-(?:proj-)?[A-Za-z0-9_-]{20,}\b")),
]
SKIP_DIRS = {
    ".git",
    "node_modules",
    ".venv",
    ".next",
    "test-results",
    "playwright-report",
    "__pycache__",
}
ALLOW_MARKER = "pragma: allowlist secret"
MAX_BYTES = 2_000_000


def _tracked_files(root: Path) -> list[Path]:
    try:
        out = subprocess.run(
            ["git", "ls-files", "-z"], cwd=root, check=True, capture_output=True, timeout=30
        ).stdout
        return [root / p for p in out.decode().split("\0") if p]
    except Exception:
        files = []
        for path in root.rglob("*"):
            if any(part in SKIP_DIRS for part in path.parts) or not path.is_file():
                continue
            files.append(path)
        return files


def _is_forbidden_env(path: Path, root: Path) -> bool:
    rel = path.relative_to(root).as_posix()
    name = path.name
    if name == ".env.example":
        return False
    return name == ".env" or (name.startswith(".env.") and rel != ".env.example")


def scan(root: Path) -> list[dict[str, object]]:
    findings: list[dict[str, object]] = []
    for path in _tracked_files(root):
        if not path.exists() or any(part in SKIP_DIRS for part in path.parts):
            continue
        rel = path.relative_to(root).as_posix()
        if _is_forbidden_env(path, root):
            findings.append({"file": rel, "line": 0, "rule": "committed-env-file"})
            continue
        try:
            if path.stat().st_size > MAX_BYTES:
                continue
            raw = path.read_bytes()
        except OSError:
            continue
        if b"\x00" in raw[:1024]:
            continue
        text = raw.decode("utf-8", errors="ignore")
        for lineno, line in enumerate(text.splitlines(), start=1):
            if ALLOW_MARKER in line:
                continue
            for rule, pattern in PATTERNS:
                if pattern.search(line):
                    findings.append({"file": rel, "line": lineno, "rule": rule})
    return findings


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", default=".")
    args = parser.parse_args()
    root = Path(args.root).resolve()
    findings = scan(root)
    if findings:
        print(f"Secret scan failed: {len(findings)} finding(s)")
        for item in findings[:50]:
            print(f"  {item['file']}:{item['line']} [{item['rule']}]")
        return 1
    print("Secret scan passed: no secrets or committed .env files detected.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
