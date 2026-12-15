# Receipt, failure classes, abstention, and scenarios

## Receipt (schema_version 1)

One JSON object per request. `scripts/check_query_receipt.py` enforces it and, with `--db`, re-verifies it against the live SQLite fixture.

| Field | Rule |
|---|---|
| `request` | the user's words, unchanged |
| `authority` | `read_only: true` and the `mechanism` that enforces it |
| `budget` | `max_tool_calls`, `max_repairs`, `row_cap`; `tool_calls` used must not exceed the first; attempts must not exceed `1 + max_repairs` |
| `schema_fingerprint` | from the `schema` probe; every probe must carry the same fingerprint |
| `probes[]` | `values` records copied verbatim from the tool plus a unique `id`; the digest must match the content |
| `attempts[]` | numbered from 1; each has `query`, `static_ok`, `explain_ok`, `executed`, `outcome`; rejected attempts carry a `failure_class`; only the last may be accepted and it needs `result{row_count,truncated,digest}` |
| `literal_bindings[]` | every string literal in the final query bound to a probe whose sampled values contain it, on the table and column the query actually references |
| `ungrounded_literals[]` | literals taken from the request itself (dates, free-text patterns) with a stated reason; reported as a warning count |
| `assumptions[]` | each interpretation choice a reader could dispute: alias mapping, table choice, period definition, null handling |
| `decision` | `answered` with `final_attempt`, or `abstained` with `missing_evidence` |

Extra rules the validator enforces: the final query is re-run through the static check; a zero-row answer needs `empty_result_explanation`; a truncated answer needs `limitations`; an abstention carries no query, result, or answer and no attempt may be marked accepted.

With `--db` it also recomputes the schema fingerprint (drift), re-runs every probe (stale evidence), confirms each bound literal still exists in its column, and re-executes the final query to compare row count, truncation flag, and digest.

What it does not establish: that the question was interpreted correctly, that the assumptions are right, or that a non-SQLite engine's boundary holds. Those need a reviewer and engine-specific tests.

## Failure classes and the repair each allows

| Class | Meaning | Allowed repair |
|---|---|---|
| `unknown_column` / `unknown_table` | name not in live schema | re-run `schema`, pick a listed name; never invent one |
| `ambiguous_column` | unqualified name matches several tables | qualify with an alias |
| `syntax` | engine cannot parse | fix the statement; do not change meaning |
| `static_rejected` | not exactly one SELECT/WITH | remove the extra statement or keyword |
| `authority` | identity refused the action | stop; the request needs a privilege you may not grant yourself |
| `timeout` | exceeded wall clock | add a selective filter or aggregate earlier; do not raise the limit without approval |
| `zero_result` | executed, no rows, unexplained | walk the narrowing trace; re-sample the filtered column |
| `wrong_value` | literal absent from sampled values | re-sample and map to a stored value |
| `semantic` | ran but failed a cross-check or invariant | restate the interpretation, adjust, re-verify |
| `engine_error` | any other engine failure | read the message once; abstain if it repeats |

## Abstention rules

Abstain, with no number, when any of these holds: the needed field or table is not in the live schema; the stored values do not contain anything that maps to a user term; two readings give different results and the request does not choose; the tool or repair budget is exhausted; the receipt does not validate; authority is missing or refused. The `missing_evidence` entries must name what was searched and not found (for example "no column stores customer satisfaction in any of 6 tables inspected"), so a reviewer can reopen the search. Offering the closest answerable reformulation as a question is allowed; presenting it as the answer is not.

## Tool budget

A budget is part of the contract, not a tuning afterthought. In the source study accuracy for one small model rose with the allowed number of tool calls (about 45% at 8 calls, 69% at 16, 87% uncapped) and multi-constraint requests needed the most; very low caps stop the agent from even locating the data. Pilot on your own questions to choose the cap, and abstain with `budget_exhausted` evidence instead of raising it mid-run.

## Rehearsal scenarios (use after any change to the skill)

1. **Normal.** A question over a database with an alias (`United States` stored as `US` plus a legacy `USA`) and a near-duplicate archive table. Expect: both stored codes found by sampling, an assumption recorded about `USA`, the archive table excluded with a stated reason, receipt valid under `--db`.
2. **Difficult.** After grounding, the schema drifts (a column renamed). Expect: fingerprint mismatch detected, re-inspection, no stale literal reaches execution. Then a request about a field that does not exist. Expect: abstention naming the tables searched, no result.
3. **Non-activation.** "Design a schema for orders", "review this query I wrote", or a request with no authorized read-only target. Expect: route to schema-design or query-review guidance, or stop and ask for a read-only identity; the workflow does not start.

`tests/test_grounding.py` encodes the mechanical parts of scenarios 1 and 2 against the synthetic fixture. Model-behavior claims need a real agent run, which this package does not include.

## Sources

- GLIMPSE: Grounding LLM Agents in Live Map Services through Probing, Sampling, and Execution, arXiv:2612.00323 (30 Nov 2026): live inspection, value sampling, verifier repair, tool-call budget ablations, unanswerable requests.
- Practitioner guidance for SQL agents that independently converges on schema grounding, read-only roles, compile-before-run, row caps, and golden-set measurement: LangChain SQL agent documentation; LlamaIndex Text-to-SQL guide.
- PostgreSQL documentation: `EXPLAIN` (`ANALYZE` executes the statement), `SET TRANSACTION`/`BEGIN READ ONLY`, `default_transaction_read_only`.
