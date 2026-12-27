# Release process & CI validation

DataSentinel releases are tag-driven and automated. This page documents the exact versioning rules, the CI/release workflow behaviour, the local checks performed before tagging v0.1.0, and the post-release verification/rollback steps.

## Version source of truth

- Root `pyproject.toml` `[project].version` is the canonical version.
- Every workspace project (`apps/*/pyproject.toml`, `packages/**/pyproject.toml`), `apps/web/package.json`, the committed OpenAPI snapshot (`apps/web/lib/api/openapi.json` `info.version`) and `CHANGELOG.md` (`## [X.Y.Z]`) must match.
- The API (`/health/live`, `/api/v1/auth/bootstrap-status`, FastAPI metadata/logs) and SDK (`datasentinel.__version__`) read installed package metadata at runtime, so there is no second hard-coded version literal to drift.
- `scripts/check_versions.py` enforces the consistency and, with `--tag vX.Y.Z`, checks the release tag. It is run in CI (backend and security jobs), in the release workflow, and by `tests/unit/test_release_metadata.py`.

## Version bump checklist

1. Update `CHANGELOG.md`: move `Unreleased` entries under `## [X.Y.Z] — YYYY-MM-DD` (or add the section).
2. Bump `version` in root `pyproject.toml`, every workspace `apps/*/pyproject.toml` and `packages/**/pyproject.toml`, and `apps/web/package.json`. Run `uv lock` (and `pnpm install --lockfile-only` if needed) so workspace package versions in `uv.lock` match.
3. Regenerate API artifacts deterministically:
   ```bash
   uv run python scripts/export_openapi.py
   pnpm --filter web generate:api
   ```
   `openapi.json` is canonical Python-serialized JSON; `schema.d.ts` is generated then formatted by Prettier via the `generate:api` script. Both are excluded/canonicalised so regeneration is byte-stable and CI drift checks pass.
4. Run the full gates locally:
   ```bash
   uv run ruff format --check . && uv run ruff check . && uv run pyright && uv run pytest -q
   pnpm --filter web format:check && pnpm --filter web lint && pnpm --filter web typecheck && pnpm --filter web test && pnpm --filter web build
   pnpm --filter web e2e   # with API/worker/beat/web running and the demo seeded
   uv run python scripts/check_versions.py --tag vX.Y.Z
   uv run python scripts/check_secrets.py
   uv run python scripts/license_audit.py
   uv export --all-packages --no-hashes --no-emit-workspace --no-emit-project --format requirements-txt -o /tmp/requirements-audit.txt && uvx pip-audit -r /tmp/requirements-audit.txt
   pnpm audit --audit-level high
   ```
5. Commit the release state, create an annotated tag (`git tag -a vX.Y.Z -m "DataSentinel vX.Y.Z"`), and push the commit and tag.

## GitHub Actions on push/tag

- **`ci.yml`** runs on `main`/`master` pushes, pull requests and `v*` tags with `permissions: contents: read`:
  - `backend`: version consistency, Ruff format/lint, Pyright, demo DB preparation, full pytest, deterministic OpenAPI snapshot check (`export_openapi.py` + `git diff --exit-code`), and `uv build --all-packages` wheel/sdist build for all 23 packages.
  - `frontend`: `generate:api` + `git diff --exit-code schema.d.ts`, Prettier `format:check`, ESLint, TypeScript, Vitest, production build.
  - `e2e`: real Postgres/Valkey services, API + worker + beat + standalone Next.js server started via `scripts/web-services.sh`, demo seed (sources, contracts, profiles, OpenLineage, dbt sample), Playwright suite.
  - `security`: `pip-audit`, `pnpm audit`, secret scan, license audit, version check, CycloneDX SBOM artifact.
  - `docker`: builds API/worker and web images with `load: true`, then runs Trivy image scans (CRITICAL/HIGH, fixable vulnerabilities only via `ignore-unfixed: true`, fails the job on findings).
- **`release.yml`** runs on every `v*` tag (`contents: write`, `packages: write`):
  1. `python3 scripts/check_versions.py --tag "$GITHUB_REF_NAME"` (fails if the tag does not match the workspace version).
  2. Installs the workspace, runs secret scan and license audit, generates `dist/sbom-python.json` (CycloneDX 1.5).
  3. Logs in to GHCR and builds/pushes lowercase `ghcr.io/<owner>/<repo>-api:{tag,latest}` and `ghcr.io/<owner>/<repo>-web:{tag,latest}`.
  4. Scans each pushed image with Trivy (same CRITICAL/HIGH fixable gate).
  5. Uploads the SBOM workflow artifact and creates (or updates) the GitHub Release with generated notes and `sbom-python.json` attached.
- **`datasentinel-contracts.yml`** validates all contract YAML files offline on PRs touching contracts, and (when `DATASENTINEL_URL` + `DATASENTINEL_API_KEY` repository variables/secrets are configured) runs them server-side with filename-derived contract names.

If a Trivy scan fails during release after images were pushed, no GitHub Release is created; fix the blocker, delete/overwrite the tag (or bump a patch release) and re-run. Images are not considered released until the GitHub Release step completes.
- **Wheel builds**: the `backend` CI job runs `uv build --all-packages --out-dir dist`, building sdists and wheels for all 23 workspace packages; every package ships a PEP 561 `py.typed` marker verified by `tests/unit/test_packaging.py`.

## Local validation performed for v0.1.0 (2026-12-21)

| Check | Command | Result |
| --- | --- | --- |
| Workflow lint + embedded shell | `actionlint` 1.7.12 + `shellcheck` 0.12.0 over `.github/workflows/*.yml` | passed (0 findings after fixes) |
| Dockerfile static check | `docker buildx build --check -f deployments/docker/api.Dockerfile .` and `.../web.Dockerfile .` | “Check complete, no warnings found.” for both |
| Version/tag check | `python scripts/check_versions.py --tag v0.1.0` | passed |
| OpenAPI/TS determinism | `export_openapi.py` + `pnpm --filter web generate:api` repeated | byte-stable (no diff on second run) |
| Backend gates | Ruff format/lint, Pyright, pytest | passed (234 tests) |
| Wheel builds | `uv build --all-packages` + wheel-only import check | passed (24 sdists + 24 wheels; PEP 561 `py.typed` present in all 24 top-level packages) |
| Frontend gates | Prettier check, ESLint, TypeScript, Vitest (41), production build, Playwright (28) | passed |
| Security scans | pip-audit, pnpm audit, secret scan, license audit, SBOM | passed; 0 known vulnerabilities, 130 components |

**Not run locally:** full Docker image builds and Trivy scans (the build sandbox had insufficient free disk space for image layers). Dockerfiles and workflow YAML were statically validated; real image builds and Trivy scans run in the `docker` CI job and the release workflow.

Bugs found and fixed during this validation pass:

1. CI OpenAPI drift check compared byte output from `export_openapi.py` against a Prettier-formatted file; `openapi.json` is now canonical Python JSON (ignored by Prettier) and `generate:api` runs Prettier on the generated TypeScript client so both drift checks are deterministic.
2. CI E2E started `pnpm --filter web start` (`next start`), which is not supported with Next.js `output: 'standalone'`; it now uses `scripts/web-services.sh start`.
3. `datasentinel-contracts.yml` used the `secrets` context in a step `if` (not allowed by GitHub Actions) and passed no `--name`, creating contracts named `default`; it now detects configuration in a prior step and derives contract names from file names.
4. The release workflow's image prefix computation single-quoted `${GITHUB_REPOSITORY}`, producing a literal placeholder; fixed and caught by ShellCheck/actionlint.
5. `deployments/docker/api.Dockerfile` did not cache-copy the three new integration workspace `pyproject.toml` files; added.

## Post-release verification

1. Confirm the `CI` and `Release` workflow runs are green for the tag commit.
2. Check the GitHub Release contains generated notes and `sbom-python.json`; download the workflow SBOM artifact and verify `metadata.component.version` matches the tag.
3. Pull both GHCR images by digest/tag and verify `/health/live` returns the expected version; confirm `latest` points to the release digest.
4. Smoke test a deployment: `/health/ready`, login, overview counts, one validation run and one dbt/OpenLineage ingestion.
5. Verify package visibility/permissions in GHCR (public vs private) matches the project policy.

## Rollback

- **Application rollback**: redeploy the previous immutable image tags (`ghcr.io/<owner>/<repo>-api:<previous>` and `-web:<previous>`). Compose users pin image tags in their deployment overlay.
- **Database**: Alembic migrations are forward-only in production. If a release includes a destructive migration (none in v0.1.0), restore the pre-release PostgreSQL backup per [`runbook.md`](runbook.md) and the recorded procedure in [`restore-drill.md`](restore-drill.md).
- **GHCR**: images are immutable by digest; if a bad release was published, move `latest` back via re-tagging the previous digest and mark the GitHub Release as pre-release or delete it.
