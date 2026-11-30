# Campaign contract

## Manifest

Required fields:

```json
{
  "campaign_id": "ragopt-001",
  "manifest_sha256": "64 lowercase hex characters",
  "corpus_sha256": "64 lowercase hex characters",
  "public_case_ids": ["dev-001"],
  "hidden_case_ids": ["hidden-001"],
  "evaluator_sha256": "64 lowercase hex characters",
  "baseline_checkpoint_sha256": "64 lowercase hex characters",
  "baseline_quality": 0.75,
  "budgets": {"max_trials": 20, "max_seconds": 3600, "max_cost_usd": 20.0},
  "promotion": {"min_quality": 0.78, "min_delta": 0.03, "max_p95_latency_ms": 900, "max_cost_usd": 10.0}
}
```

`manifest_sha256` is the campaign's frozen external identifier. Compute it from the reviewed canonical manifest according to the campaign's documented serialization rule; the bundled validator checks format and ledger binding, not a self-referential digest calculation.

## Ledger row

Each JSONL row requires:

```json
{
  "sequence": 1,
  "campaign_id": "ragopt-001",
  "manifest_sha256": "...",
  "candidate_id": "c1",
  "checkpoint_sha256": "...",
  "parent_checkpoint_sha256": "...",
  "status": "evaluated",
  "quality": 0.81,
  "p95_latency_ms": 850,
  "cost_usd": 7.0,
  "elapsed_seconds": 420,
  "evidence_valid": true,
  "leakage_detected": false,
  "eligible": true,
  "selected": true,
  "reason": "highest-quality eligible checkpoint"
}
```

Allowed statuses are `submitted`, `failed`, `rejected`, and `evaluated`. Only evaluated candidates may be eligible or selected. Exactly one candidate may be selected; it must be the highest-quality eligible candidate (ties resolve by lower cost, then lower latency, then earlier sequence). Failed and rejected rows remain in the ledger and use `null` for unavailable metrics.

## Trust-boundary evidence

Retain outside the agent workspace:

- mount/network policy and effective access probe;
- protected-path and protected-digest inventory;
- evaluator and hidden-split digests;
- candidate artifact and workspace digests;
- evidence-resolution report;
- leakage scan result;
- complete budget and failure accounting;
- promotion or no-promotion receipt;
- clean replay and rollback receipt.
