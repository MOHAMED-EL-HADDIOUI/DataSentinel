# Security Policy

## Reporting a vulnerability

Please **do not** open public issues for security vulnerabilities. Report suspected vulnerabilities privately to the maintainers (e.g. via GitHub private vulnerability reporting on the repository, or `security@datasentinel.example`). Include:

- affected version / commit,
- reproduction steps or proof of concept,
- impact assessment,
- suggested remediation if known.

We aim to acknowledge reports within 3 working days and to provide a remediation plan within 10 working days. We will credit reporters in release notes unless you prefer to remain anonymous.

## Supported versions

| Version | Supported |
| --- | --- |
| 0.1.x | ✅ security fixes |

## Security model summary

- **Authentication**: opaque random session tokens stored as SHA-256 hashes (HttpOnly, SameSite=Lax cookie) with double-submit CSRF protection on cookie-authenticated mutations, or Bearer API keys (`ds_…`, SHA-256 hashed, scoped, revocable, optional expiry, role-capped).
- **Authorization**: server-side RBAC for five roles; API-key scopes further restrict permissions. Tenant scoping is enforced in every repository query and use case.
- **Secrets**: source credentials (PostgreSQL passwords, S3 access key/secret/session token), notification secrets/signing keys/action tokens and PagerDuty routing keys are encrypted at rest with Fernet (`DATASENTINEL_ENCRYPTION_KEY`). Invitation, session and API-key tokens are stored only as SHA-256 hashes. Secrets are never returned by the API or written to logs, audit events, metric labels or error messages.
- **Query safety**: contract rules compile to parameterized SQL with dialect-quoted identifiers. `sql_predicate` is restricted to a single validated boolean expression (no subqueries, comments, statement separators or function calls). PostgreSQL sources use read-only sessions and statement timeouts.
- **SSRF**: PostgreSQL hosts, S3 endpoints and notification destinations (webhook, Slack, Teams, PagerDuty) are validated; cloud metadata endpoints are always blocked, and loopback/private/link-local targets require `DATASENTINEL_ALLOW_PRIVATE_SOURCE_HOSTS=true`. Local file connectors (CSV/Parquet/JSONL, DuckDB, SQLite) are confined to `DATASENTINEL_ALLOWED_FILE_ROOTS` with symlink escape checks.
- **Privacy**: no raw rows or example values are persisted by default. Profiles store aggregates; top values are opt-in. OpenTelemetry/Prometheus labels are bounded and never contain asset ids, SQL or emails.
- **Production configuration**: startup fails fast in `APP_ENV=production` if default secrets, weak `SESSION_SECRET`, missing encryption key or wildcard CORS are configured; API docs/OpenAPI are disabled.

See [`docs/security/threat-model.md`](docs/security/threat-model.md) for the full threat model, abuse cases and known residual risks.

## Dependency and secret hygiene

- `uv.lock` and `pnpm-lock.yaml` are committed; container images are pinned.
- CI runs lint, type checks, tests (including a dedicated security suite), OpenAPI drift checks and Docker builds. Dependabot is configured for Python, npm, GitHub Actions and Docker ecosystems.
- Never commit `.env` files, private keys or customer data. Report accidental commits immediately so secrets can be rotated.
