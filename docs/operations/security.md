# Security & supply-chain scanning, licenses, and SBOM

DataSentinel ships three local scripts used by developers and CI, plus a CycloneDX SBOM for the Python runtime dependency set.

## Scripts

| Script | What it checks | Exit code |
| --- | --- | --- |
| `scripts/check_secrets.py` | Tracked files for private keys, AWS/GitHub/Slack/Stripe/OpenAI-style tokens, DataSentinel `ds_…` API keys, and committed `.env` files (`.env.example` allowed). Lines with `# pragma: allowlist secret` are skipped for intentional fixtures. | `0` clean, `1` findings |
| `scripts/license_audit.py` | Installed Python distributions for strong copyleft (`GPL`/`AGPL`; `LGPL` is allowed). Reports packages without licence metadata for manual review. | `0` clean, `1` GPL/AGPL found |
| `scripts/generate_sbom.py` | Emits a CycloneDX 1.5 JSON SBOM (`bomFormat`, `specVersion`, `metadata`, `components` with PURLs and licences) for installed Python runtime dependencies. | `0` |
| `scripts/load_test.py` | Not a security tool; see `docs/operations/load-test.md`. | — |

Dependency vulnerabilities are checked with `pip-audit` (Python lock export) and `pnpm audit` (frontend lockfile) as shown below.

## Local run & recorded results (2026-12-20; dependency counts refreshed 2026-12-22)

```bash
# 1. Export the resolved runtime/workspace dependency set from uv.lock
uv export --all-packages --no-hashes --no-emit-workspace --no-emit-project \
  --format requirements-txt -o /data/tmp/opencode/requirements-audit.txt

# 2. Python vulnerability audit
uvx pip-audit -r /data/tmp/opencode/requirements-audit.txt
# No known vulnerabilities found

# 3. Frontend audit
pnpm audit --audit-level high
# No known vulnerabilities found

# 4. Secret scan
uv run python scripts/check_secrets.py
# Secret scan passed: no secrets or committed .env files detected.

# 5. License audit
uv run python scripts/license_audit.py
# License audit inspected 130 Python distributions.
#    No GPL/AGPL dependencies detected among installed packages.

# 6. SBOM
uv run python scripts/generate_sbom.py --output docs/operations/sbom-python.json
# Wrote CycloneDX SBOM with 130 components to docs/operations/sbom-python.json
```

Finding fixed during the hardening pass: `cryptography 46.0.7` was flagged by `pip-audit` for `PYSEC-2026-3552`, `PYSEC-2026-3553`, `PYSEC-2026-3554` and `GHSA-537c-gmf6-5ccf`; the constraint was raised to `cryptography>=51,<52` and the lockfile updated to `51.0.1`, after which `pip-audit` reports no known vulnerabilities.

The SBOM snapshot lives at [`docs/operations/sbom-python.json`](sbom-python.json). It covers the Python environment (API/worker/CLI packages); the dashboard's pnpm dependencies are locked by `pnpm-lock.yaml` and audited by `pnpm audit`.

## CI integration

Backend CI enforces a coverage gate (`--cov-fail-under=85`; current total ≈87%).

`.github/workflows/ci.yml` includes a `security` job that runs on every push, pull request and release tag:

1. `uv sync --all-packages --frozen`
2. Export requirements + `pip-audit` via `uvx`
3. `pnpm install --frozen-lockfile` + `pnpm audit --audit-level high`
4. `uv run python scripts/check_secrets.py`
5. `uv run python scripts/license_audit.py`
6. `uv run python scripts/check_versions.py`
7. `uv run python scripts/generate_sbom.py --output sbom-python.json` and uploads the SBOM as a workflow artifact.

The `docker` CI job builds both images, loads them locally and runs **Trivy** image scans (severity `CRITICAL,HIGH`, `ignore-unfixed: true`, fail on findings) for the API/worker and web images.

`.github/workflows/release.yml` runs on `v*` tags: it verifies that the tag/version/changelog all agree via `scripts/check_versions.py --tag`, runs secret and license checks, builds and pushes the API/worker and web images to GHCR (tagged with the release version and `latest`), scans both images with Trivy, regenerates the CycloneDX SBOM, uploads it as an artifact and attaches it to the GitHub Release with generated release notes. Full procedure and rollback: [`release.md`](release.md).

## Remaining recommendations for production operators

- Container scanning is implemented in CI/release with Trivy for fixable CRITICAL/HIGH vulnerabilities (`ignore-unfixed: true`). For stricter policies (e.g. also block unfixed or MEDIUM findings, or scan at registry admission), configure your registry/cloud scanner in addition; local sandbox disk limits still prevent full image builds locally, so real builds/scans run in GitHub Actions.
- Sign images and SBOM with Sigstore/cosign if required by your supply-chain policy.
- Rotate API keys, source passwords and `DATASENTINEL_ENCRYPTION_KEY` per the runbook; use a secret manager rather than `.env` files in production.
- Keep `DATASENTINEL_ALLOW_PRIVATE_SOURCE_HOSTS=false` and restrict `DATASENTINEL_ALLOWED_FILE_ROOTS` in production.
