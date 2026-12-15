# Engine adapters

The method needs five operations. `scripts/grounded_sqlite.py` implements them for SQLite so the workflow is runnable offline; port the same five to your engine and keep the same outputs (the receipt validator only needs the probe record shape and a result digest).

| Operation | Contract |
|---|---|
| `schema` | tables, columns, types, keys; a fingerprint over names, types, keys (not row counts) |
| `values` | top-N stored values of one column with counts, `distinct_total`, `truncated`, optional `where` |
| `count` | row count for a table with an optional filter (narrowing trace, join overlap, fan-out) |
| `explain` | compile or dry-run without executing; returns an error class on failure |
| `run` | execute under the read-only boundary with timeout and row cap; returns `row_count`, `truncated`, order-insensitive digest |

## SQLite (shipped)

Boundary in `connect_ro`: file opened `mode=ro`, `PRAGMA query_only=ON`, authorizer allowing only `SELECT`, `READ`, `FUNCTION`, `RECURSIVE`, a progress handler for the wall-clock timeout, and a value-length limit. Tests bypass the text check on purpose to prove the connection still refuses `INSERT`, `DROP`, `ATTACH`, and `PRAGMA query_only=OFF`. Limits: extension loading relies on the Python default (disabled); user-defined functions are not inspected.

## PostgreSQL

- Introspect with `information_schema.columns` and `pg_catalog` (comments via `col_description`). `information_schema` shows only objects the connecting role can access, which is what you want the model to see.
- Boundary: a login role granted only `SELECT` on allow-listed schemas, column grants for sensitive columns, `statement_timeout`, and an explicit `BEGIN READ ONLY` per query. `default_transaction_read_only` is a default a session can change, so treat it as a seatbelt behind the grants. A `SELECT` may call functions with side effects or heavy cost; privileges, not text filters, decide what is callable.
- Compile-only: `EXPLAIN (FORMAT JSON)` plans without executing. Never add `ANALYZE` here. Gate on the plan's total cost against a threshold you calibrate, and return the cost to the repair loop on rejection.
- Value sampling: `SELECT col, count(*) FROM t GROUP BY col ORDER BY 2 DESC, 1 LIMIT 60`; for large tables use a bounded predicate or a `TABLESAMPLE` and report that the sample is partial.

## Snowflake

- Introspect with `INFORMATION_SCHEMA` views or `SHOW`/`DESCRIBE` for the current role; use a role with `USAGE` and `SELECT` only on the intended objects and a warehouse with a statement timeout and resource monitor.
- Compile-only: `EXPLAIN` returns the plan without running the statement. Check the current documentation for the output formats you rely on.
- Semantic views or governed models, where they exist, are evidence about meaning; still sample stored values, because a governed name does not tell you the stored code.
- Row cap and cost: put `LIMIT` in the wrapper and set `STATEMENT_TIMEOUT_IN_SECONDS` at the session or warehouse level.

## BigQuery

- Introspect with `INFORMATION_SCHEMA.COLUMNS` per dataset; use a service identity with `bigquery.dataViewer` on the datasets and permission to run jobs in a quota-limited project.
- Compile-only: a dry-run query job validates the statement and reports bytes it would process without running it. Set a maximum bytes billed on the real run and reject plans above your threshold.
- Value sampling can scan whole columns; use partition filters and report when a sample is partial.

## REST and map services

Same contract with different verbs: list layers or endpoints, read a live field list, request distinct values with a cap, and test each filter with a count-only call before the final request. In the source study these three probes (inspect, sample, test) plus a deterministic verifier produced the accuracy gain; plans referenced catalog IDs and a deterministic step filled in URLs so an endpoint could not be invented.

## Porting checklist

1. The identity is read-only by privilege and you proved a write attempt fails.
2. Compile-only never executes (prove with a statement that would be visible if it ran, on synthetic data).
3. Timeout, row cap, and cell clipping are enforced by the connection or wrapper.
4. `values` reports `distinct_total` and `truncated`.
5. The digest is computed over the same canonical rows the receipt records.
6. Tests cover a bypassed text check, a runaway query, a hostile identifier, and an unreadable target.
