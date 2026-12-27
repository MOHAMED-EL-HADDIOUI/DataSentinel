# ADR-0018: S3-compatible object storage connector via presigned-URL DuckDB scans

- Status: Accepted
- Date: 2026-12-21
- Owners: Data Platform Engineer, Security Engineer

## Context

CSV/Parquet/JSONL data increasingly lives in object storage instead of on the DataSentinel host. A connector must read it lazily (no bulk download into the worker or metadata DB), must never expose cloud credentials to DuckDB/SQL/logs, and must be verifiable locally without real AWS infrastructure.

## Decision

- Add `SourceType.S3` (`s3`) and workspace package `datasentinel-connectors-s3` (deps: `boto3`, connectors-base/duckdb, domain, profiler). No server-side SDK state is cached across sources; each source builds its own boto3 client from its config + encrypted secret.
- Configuration (safe config): `bucket` (required), optional `prefix` (access is confined to objects under it), `region` (default `us-east-1`), optional `endpoint_url` for S3-compatible storage (MinIO/R2/Spaces/local Moto). Secret (Fernet-encrypted): `access_key_id`, `secret_access_key`, optional `session_token`; unknown keys rejected.
- Execution: discovery lists objects with `list_objects_v2` under the prefix (`.csv`/`.parquet`/`.jsonl`/`.ndjson` only; qualified names are prefix-relative). Profiles and checks reuse the DuckDB runner and files scan SQL, but each object is addressed by a short-lived **presigned GET URL** (≤3600 s), so DuckDB fetches over HTTPS without any credential material in DuckDB settings, SQL text or logs. Objects are never downloaded into Python; only aggregates return.
- Error hygiene: every surfaced message passes a scrubber that replaces issued presigned URLs and redacts `AWSAccessKeyId`/`Signature`/`X-Amz-Signature` parameters and the access key id (DuckDB error text can embed the fetched URL). Missing objects raise `asset_not_found`; missing referenced assets surface as `reference_not_found`; endpoint outages are transient; missing bucket/access-denied are reported safely by `test_connection`.
- Endpoint validation: scheme http/https, host required, no embedded credentials/fragment; cloud metadata hosts/IPs always blocked; private/loopback literal IPs require `DATASENTINEL_ALLOW_PRIVATE_SOURCE_HOSTS=true` (consistent with PostgreSQL sources). Hostnames are not DNS-resolved at validation time (operator-configured trusted endpoints); boto3 connects to the configured endpoint and DuckDB follows redirects only to the presigned target.
- Factory wiring, workspace membership, Dockerfile cache copies, and the web source form (bucket/prefix/region/endpoint + credential fields, blank-on-edit keeps stored secret) are updated.

## Alternatives considered

- DuckDB `httpfs` with S3 credentials set via `SET s3_access_key_id=…`: rejected — credentials would live in the DuckDB process settings and potentially in error text/catalog state; presigned URLs keep signing in boto3 and expire automatically.
- Streaming objects through Python into DuckDB: rejected — breaks lazy SQL pushdown and memory bounds for large files.
- Anonymous/public-bucket support: deferred — credentialed read-only keys scoped to one bucket/prefix are the safe default.

## Consequences

- S3 sources support the full allowlisted rule set (including referential integrity between objects in the same bucket/prefix) and FULL/SAMPLE profiling.
- Presigned URLs are capability URLs for their TTL: they are generated per query, scrubbed from outputs, and never persisted; worker logs must still be treated as sensitive operational data.
- Endpoint integrators (MinIO/R2) work through `endpoint_url`; path/virtual-host addressing follows botocore defaults for the endpoint.

## Validation

`tests/contract/test_s3_connector.py` and `tests/integration/test_s3_connector.py` run against a local Moto S3 server (ThreadedMotoServer): discovery with prefix confinement, FULL profile, not-null/referential/date/drift checks across CSV/Parquet/JSONL, missing-reference handling, metadata/private endpoint rejection, missing-bucket reporting, credential requirements, and secret/signature scrubbing assertions; plus the full API → worker → incidents flow.
