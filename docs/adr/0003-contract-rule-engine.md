# ADR-0003: Strict contracts compiled to allowlisted, parameterized SQL

- Status: Accepted
- Date: 2026-11-10
- Owners: Data Platform Engineer, Data Quality Engineer, Security Engineer

## Context

Checks must be expressive enough for real data contracts yet impossible to turn into arbitrary SQL execution or injection vectors. Users make typos; silently ignoring an unknown rule or option creates false confidence. Local files and databases need identical rule semantics.

## Decision

- Contracts are validated by Pydantic models with `extra="forbid"`. Unknown rule types, unsupported fields for a rule type, missing required fields, duplicate check ids, invalid cron/timezone/regex/duration and unsafe predicates are rejected with field paths and YAML line/column numbers (a custom strict YAML loader also rejects duplicate mapping keys).
- Stored specifications contain only fields valid for each rule type (`CheckSpec.storage_dict()`), ensuring round-trip re-validation.
- Each check is compiled by the engine into a `CompiledCheck` with an allowlisted `rule_type` and rule-specific parameters.
- Relational connectors compile rules using `connectors/base/rule_sql.py`:
  - **Values are always bound parameters** (`%s` for PostgreSQL, `?` for DuckDB); test payloads such as `paid'); DROP TABLE …` never appear in SQL text.
  - **Identifiers come from discovered asset metadata** and are quoted through the dialect (`"` doubled); NUL/control characters are rejected.
  - **Dialect differences** (regex `~` vs `regexp_matches`, `DOUBLE PRECISION` vs `DOUBLE`, `PERCENTILE_CONT … WITHIN GROUP` vs `QUANTILE_CONT`, boolean/json MIN/MAX via text cast) live in `SqlDialect` subclasses.
- `sql_predicate` is the only rule embedding an expression. A custom tokenizer accepts identifiers, literals, comparisons, `AND/OR/NOT`, `IN`, `BETWEEN`, `LIKE`, `IS NULL`, `CASE`, `CAST` and rejects statements, comments, subqueries and function calls. It is documented as a restricted syntax, not general SQL.
- Result semantics are explicit: `retryable` connector errors are distinguished from check-level errors; freshness assumes naive timestamps are UTC; accepted-validity rules treat NULL as invalid unless `allow_null: true`; uniqueness uses SQL `GROUP BY` semantics (documented in the rule catalog).

## Alternatives considered

- Generic string templates with escaping: rejected — error-prone and hard to test.
- Arbitrary custom SQL checks: rejected for v1 — violates the query-safety requirement.
- Letting each connector define its own contract schema: rejected — drift between sources and weaker validation.

## Consequences

- Adding a rule requires changes in contracts + rule compiler + docs + tests.
- `referential_integrity`, `date_parseable` and `distribution_drift` were added in ADR-0007 following the same allowlisted/parameterized compilation approach.

## Validation

`tests/unit/test_contracts.py`, `tests/unit/test_rule_sql.py`, `tests/contract/test_connectors.py`, `tests/security/test_api_security.py` and integration tests exercise parsing errors, quoting, parameter binding, evaluation semantics and injection attempts.
