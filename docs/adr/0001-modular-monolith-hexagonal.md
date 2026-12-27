# ADR-0001: Modular monolith with hexagonal boundaries

- Status: Accepted
- Date: 2026-11-10
- Owners: System Architect, Tech Lead

## Context

DataSentinel must serve an API, run asynchronous data scans, keep a rich domain model and evolve quickly with a small team. A microservices-first split would add networking, deployment, schema-evolution and observability overhead before the domain model is validated.

## Decision

Build a **modular monolith** deployed as an API process and isolated Celery worker/beat processes sharing one PostgreSQL metadata database. Enforce **Ports & Adapters / Clean Architecture** dependency rules:

- `datasentinel-domain` and `datasentinel-anomaly` depend only on the standard library.
- `datasentinel-contracts`, `datasentinel-engine`, `datasentinel-profiler` and `datasentinel-connectors-base` are framework-free.
- `datasentinel-application` owns use cases, DTOs and ports (`Repository`, `ConnectorProvider`, `OutboxDispatcher`), and never imports FastAPI, SQLAlchemy, Celery or connector implementations.
- Adapters (`datasentinel-persistence`, `connectors-postgres|mysql|duckdb|files|sqlite|s3|factory`, `datasentinel-api`, `datasentinel-worker`, `apps/web`) implement or call inward.

A dedicated `datasentinel-connectors-factory` package (not in the original sketch) wires concrete connectors to the `ConnectorProvider` port so both API and worker share it without application importing vendor drivers.

## Alternatives considered

- Microservices per bounded context: rejected for v1 — operational cost outweighs isolation benefits.
- Single package with FastAPI + SQLAlchemy everywhere: rejected — domain tests would require infrastructure and SQL safety logic would leak into routes.

## Consequences

- One repository, one lockfile per ecosystem, simple local Compose deployment.
- Worker can later be extracted if profiler/connector workload requires separate scaling; module boundaries already support that.
- Boundary discipline must be reviewed; a test asserts the domain package imports no frameworks (see `tests/unit/test_domain.py`).

## Validation

- Dependency inspection via tests and code review; ruff/pyright; CI checks.
- Worker and API run as separate processes with separate commands and resource limits in Compose.
