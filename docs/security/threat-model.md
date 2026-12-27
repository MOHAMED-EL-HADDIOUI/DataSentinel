# Threat model & privacy model

## Assets to protect

1. **Source credentials** (PostgreSQL passwords, webhook signing secrets) and the encryption key.
2. **Customer data in sources** — DataSentinel must not copy raw rows or expose example values.
3. **Metadata & check evidence** — asset names, schemas, aggregate metrics, incident history.
4. **User accounts, sessions and API keys.**
5. **Availability/integrity of the control plane and its queue.**

## Trust boundaries

```
Browser ──(TLS / reverse proxy)──► Next.js web ──(internal network)──► FastAPI ──► PostgreSQL / Valkey
                                              │                           │
                                              │                           └──► Sources (databases, files)
                                              └── generated client / proxy
CI / CLI / OpenLineage producers ──(Bearer API key)──► FastAPI
Public webhooks (outbound) ◄── Worker
```

- The browser is untrusted. All authorization and validation decisions happen server-side; hiding UI controls is never a security control.
- Sources are semi-trusted: data and errors from sources are treated as untrusted input (sanitized messages, parameterized SQL).
- Webhook destinations are untrusted URLs (SSRF surface).

## Threats, mitigations and residual risks

| # | Threat | Mitigation | Residual risk / notes |
| --- | --- | --- | --- |
| T1 | SQL injection via contract values | Bound parameters for all values (`accepted_values`, bounds, regex, string length); payloads never interpolated | — |
| T2 | SQL/identifier injection via asset/column names | Identifiers always dialect-quoted (`"` doubled); assets come from discovery; NUL/control chars rejected; contract `asset.name`/`source` must match registered asset | A malicious source owner could create odd identifiers; quoting keeps them inert |
| T3 | Arbitrary SQL via custom predicate | `sql_predicate` restricted grammar: no statements, comments, subqueries, function calls; balanced tokens; docs explain POSIX regex/case rules | Expression runs as `WHERE`-style predicate in a `COUNT` query only; sources are read-only sessions |
| T4 | Credential leakage in API/logs/errors | Secrets (source passwords/S3 keys/credentials, webhook and Slack signing secrets, Teams action tokens, PagerDuty routing keys) encrypted with Fernet in `secret_encrypted` and excluded from response schemas; invitation/session/API-key tokens stored only as SHA-256 hashes; errors sanitized; structlog redaction processor; audit metadata never contains secrets; tests assert no leaks | Process memory holds decrypted secret briefly while opening a connector or sending a notification |
| T5 | SSRF via PostgreSQL host / S3 endpoint | PostgreSQL: validate host syntax (no URI/credentials), resolve DNS, block metadata IPs always, block loopback/private/link-local unless `DATASENTINEL_ALLOW_PRIVATE_SOURCE_HOSTS=true`, connect via the validated IP (`hostaddr`) to prevent DNS rebinding. S3: validate endpoint URL (http/https, host required, no credentials/fragment), block metadata hosts/IPs always, gate private/loopback literal IPs; boto3 connects only to the operator-configured endpoint and DuckDB follows redirects only to presigned targets | Admin explicitly allowing private hosts accepts internal-network reachability; S3 endpoint hostnames are operator-configured and not DNS-resolved during validation |
| T6 | SSRF via webhook / chat / PagerDuty URLs | URL validation (http/https only, no embedded credentials, length limits), DNS/IP policy identical to sources, redirects disabled (`follow_redirects=False`), re-validated at delivery time for generic webhooks, Slack/Teams incoming webhooks and optional PagerDuty `events_url` overrides; 4xx/5xx handling | DNS rebinding between validation and connect is theoretically possible; run in egress-restricted network for strict isolation. The default PagerDuty endpoint is fixed at `https://events.pagerduty.com/v2/enqueue`. |
| T7 | Local file access outside allowed roots | `Path.resolve(strict=True)` + root containment check; symlinks escaping roots skipped/denied; traversal in asset names rejected; DuckDB and SQLite file paths validated | Allowed roots should be minimal and read-only for the worker user |
| T8 | Tenant isolation bypass | Every repository query and mutation filters by `organization_id`; assets/sources/contracts/runs/incidents/keys are resolved through org-scoped methods; tests create a second org and verify 404/empty results | PostgreSQL RLS was not added (deferred as defense in depth) |
| T9 | RBAC / scope bypass | Role permissions + API-key scopes evaluated in `require_permission` in every service; API-key role capped by creator role; last OWNER protected; tests cover viewer/analyst/engineer/admin/owner and scoped keys | — |
| T10 | Session hijacking / CSRF / XSS | Opaque 256-bit tokens stored hashed; HttpOnly + SameSite=Lax (+ Secure on HTTPS); double-submit CSRF header required for cookie mutations; React escapes output; Content-Security-Policy set on web with a per-request nonce (`script-src 'self' 'nonce-…' 'strict-dynamic'`, `frame-ancestors 'none'`, object-src none; `'unsafe-eval'` only in development for HMR; `style-src` retains `'unsafe-inline'` for framework styles) and on API JSON responses (`default-src 'none'; sandbox`, docs path exempt in development); no third-party scripts and no `dangerouslySetInnerHTML` | Residual: `style-src 'unsafe-inline'` remains for Next.js inline styles. Session fixation is prevented by issuing new tokens at login; expired/revoked sessions and terminal invitations older than 30 days are purged hourly |
| T11 | Brute-force login | scrypt password hashing, uniform error messages, dummy hash verification for unknown emails, sliding-window rate limits (10/min/IP for login/bootstrap, 30/min for source tests/profile starts, 20/min for channel/webhook tests, 600/min OpenLineage ingest, 60/min dbt ingest) | Default in-process limiter is per API instance; set `RATE_LIMIT_BACKEND=valkey` to share sliding-window state across replicas (falls back to a local window with a warning if Valkey is unreachable), and use gateway limits for strict enforcement |
| T12 | API key leakage | High-entropy `ds_` keys shown once, only prefix + SHA-256 hash stored, scopes/expiry/revocation, last-used timestamp, audit events on create/revoke | Keys in CI must be stored as masked secrets |
| T13 | Malicious OpenLineage/dbt payloads | Strict Pydantic validation (types, lengths, timezone-aware timestamps, event type enum), payload size limits at proxy/server, idempotent upserts; invalid events → 422 with path+message | Oversized JSON bodies rely on the reverse proxy/body limits |
| T14 | Queue/task abuse, duplicate execution | Runs only created by authenticated users with permissions or scheduler; atomic claim; unique delivery constraints; outbox retry counters; rate limits on expensive endpoints | Celery/Valkey should not be exposed publicly |
| T15 | Raw data leakage through profiles | Aggregate-only SQL; raw rows never fetched into Python; top values opt-in, disabled by default, bounded (≤20); no sample values in logs/traces; profile JSON contains only aggregates | Opt-in top values may contain sensitive values — UI and docs warn; use column exclusion for sensitive columns |
| T16 | Secrets in production config | `validate_for_runtime` fails fast in production if default/weak session secret, missing encryption key or wildcard CORS; API docs/OpenAPI disabled; metrics hidden without token | Container/orchestrator secret managers still recommended (adapter-friendly `secret_ref` design) |
| T17 | Dependency / supply chain | Lockfiles committed, images pinned, Dependabot configured, CI lint/tests/build; CI security job runs `pip-audit` (exported lock), `pnpm audit`, secret scan (`scripts/check_secrets.py`), license audit (`scripts/license_audit.py`) and version consistency; CI/release build and scan both container images with Trivy (CRITICAL/HIGH fixable gate); release workflow emits a CycloneDX SBOM; no dynamic imports of untrusted code | SBOM covers Python runtime packages (see `docs/operations/sbom-python.json`); container scans ignore unfixed vulnerabilities by default and should be complemented by registry admission scanning for stricter policies |
| T18 | Audit tampering | Audit events stored in the metadata DB with actor, action, target and safe metadata; append-only by API design | Database administrators can alter records; ship audit logs to an append-only sink for regulated environments |

## Privacy model — what leaves a source

| Data | Stored in DataSentinel? | Notes |
| --- | --- | --- |
| Raw rows / cell values | **No** (default) | Only aggregate SQL results are fetched. Top values are opt-in per profile run. |
| Column names, types, nullability | Yes | Schema snapshots with fingerprints |
| Asset owner, tags, description | Yes | Catalogue metadata curated via contracts or `PATCH /api/v1/assets/{id}` (`assets:write`, audited) |
| Row count, size, freshness | Yes | Table and column aggregates |
| Null counts/percentages, distinct counts, min/max, mean/stddev, quantiles, lengths | Yes | Column profiles & distribution histograms |
| Histograms (10 buckets) | Yes | Numeric columns only, aggregate counts per bucket |
| Top values | Opt-in only | Enable explicitly in the profile dialog; up to 20 values per column; stored in profile JSON |
| Check aggregates (counts, minimums, invalid counts…) | Yes | Incident evidence stores these aggregates only |
| Error messages | Sanitized | Truncated, first line, no connection strings or secrets |

Notification payloads sent to configured webhook, email, Slack, Microsoft Teams or PagerDuty destinations contain aggregate incident metadata only (title, severity, asset name, check key, observed/expected aggregates, explanation, incident URL); raw rows, sample values and signing secrets are never included. PagerDuty routing keys are encrypted at rest (Fernet) and appear only in the JSON request body to the Events API endpoint. AI-assisted diagnosis is not enabled in v1; no data leaves the deployment to any LLM provider.

## Security testing coverage

- `tests/unit/test_security_units.py`: hashing, token formats, Fernet tamper detection, redaction, SSRF URL rules, production config validation, env aliases.
- `tests/security/test_api_security.py`: SQL injection payloads end-to-end, predicate injection rejection, quoted column names, secret non-leakage in errors/audit/API, SSRF webhook blocking, CORS/security headers, metrics token protection, unauthenticated endpoint matrix.
- `tests/integration/test_auth_api.py`, `test_sources_assets.py`, `test_incidents_notifications.py`: CSRF, RBAC matrix, API key scopes/revocation, rate limiting, tenant isolation, encrypted secret storage.
- `tests/contract/test_connectors.py`: read-only PostgreSQL session enforcement, path traversal/symlink escape, identifier injection.
