---
name: bounded-rag-optimization-experiment
description: >-
  Use when an agent will iteratively optimize a RAG pipeline against a public development set while hidden evaluation, grader integrity, budgets, candidate provenance, and checkpoint promotion must remain controlled.
version: "1.0.0"
license: MIT
---

# Bounded RAG Optimization Experiment

Run RAG optimization as a controlled campaign, not an open-ended prompt loop. Produce a replayable ledger and promote the best valid checkpoint—not the latest candidate.

## When to Use

- An agent may change retrieval, reranking, chunking, prompts, or synthesis across many trials.
- Public feedback is allowed, but hidden questions or grading logic must remain inaccessible.
- Quality gains must be balanced against latency, cost, leakage, and evidence validity.
- Every attempted candidate and promotion decision needs provenance and rollback evidence.

Do **not** activate for one-off architecture advice, ordinary RAG evaluation without optimization, or a campaign that cannot structurally isolate hidden material and the trusted grader. Use `rag-evaluation-matrix` for architecture comparison without an optimizing agent.

## 1. Freeze the campaign contract

Create a campaign manifest before the first trial. Record immutable digests for the corpus, public and hidden splits, evaluator, model/runtime, baseline checkpoint, and policy. Freeze:

- wall-clock, trial, token, and monetary budgets;
- quality, latency, cost, citation, and safety metrics;
- invalidation rules and tie-breakers;
- promotion thresholds and rollback target.

Use the field contract in [references/campaign-contract.md](references/campaign-contract.md). Never place hidden question text, gold labels, grader code, or secrets in the agent workspace or public feedback.

## 2. Separate trust zones

Use five explicit boundaries:

1. **Agent workspace:** editable pipeline code and public fixtures only.
2. **Candidate service:** immutable candidate artifact addressed by digest.
3. **Public evaluator:** returns bounded development metrics and permitted diagnostics.
4. **Trusted host grader:** owns hidden inputs, gold data, and promotion logic.
5. **Evidence store:** append-only ledger plus immutable manifests, traces, and receipts.

Network or filesystem policy must prevent the agent and candidate service from reading trusted-host paths. A prompt instruction is not isolation.

## 3. Establish the baseline

Evaluate the baseline through the same candidate interface, budgets, evidence validator, and host grader. Record corpus and workspace digests, per-case outputs, resolved evidence IDs, metric versions, latency, usage, and cost. If baseline replay is not stable within the declared tolerance, stop and repair the harness.

## 4. Admit one immutable candidate at a time

For every attempt, append a ledger row before evaluation with sequence number, parent checkpoint, change summary, artifact digest, workspace digest, model/runtime identity, and cumulative budget. Never overwrite rejected or failed attempts. Reject candidates that exceed budget, cannot be reproduced, or alter protected evaluator material.

## 5. Validate evidence before quality

Resolve every cited evidence ID against the frozen corpus. Fail closed on unknown IDs, stale corpus digests, malformed citations, or a candidate-supplied grader result. Keep evidence validity separate from answer quality: a fluent answer cannot compensate for fabricated or unresolved evidence.

## 6. Scan for leakage and provenance violations

Before hidden evaluation, compare the candidate workspace and artifact against allowlisted source paths and known protected digests. Check copied hidden fixtures, grader fragments, answer keys, unexpected archives, generated caches, and undeclared external data. A high-scoring leaked candidate is ineligible; retain its ledger record and reason.

## 7. Evaluate in two stages

Run public development evaluation first. The trusted host may evaluate an admitted immutable checkpoint on hidden data, but must return only predeclared aggregate feedback during the campaign. Record complete-trial accounting: failures, timeouts, invalid evidence, and budget exhaustion remain rows rather than disappearing from the denominator.

## 8. Promote the best valid checkpoint

Filter candidates by all eligibility gates before ranking. Apply frozen quality, latency, cost, and safety thresholds, then compare eligible candidates using the declared objective and tie-breakers. Promote only when the gain over the current checkpoint clears the minimum delta. A later regression never replaces an earlier best checkpoint.

The promotion receipt binds campaign ID, selected candidate digest, baseline/current digest, metric bundle digest, eligibility evidence, decision rule version, and rollback target. If no candidate qualifies, emit a signed or checksummed no-promotion receipt.

## 9. Replay and close

Replay the selected checkpoint from immutable inputs in a clean environment. Verify the artifact digest, corpus digest, evaluator digest, selected metrics, and ledger chain. Preserve every candidate row, budget totals, rejection reason, promotion receipt, and rollback target. Do not delete failed trials to make the campaign look cleaner.

## Deterministic validator

Validate the manifest and JSONL ledger offline:

```bash
python scripts/validate_campaign.py --manifest campaign.json --ledger candidates.jsonl
```

The validator checks required digests and budgets, disjoint public/hidden identifiers, monotonic unique sequence numbers, manifest binding, complete candidate accounting, eligibility consistency, and best-valid checkpoint selection. It does not run models or prove operating-system isolation.

## Stop Conditions

Stop without promotion when hidden/grader isolation is unproven, protected material appears in a candidate, evidence cannot be resolved, immutable identifiers drift, budgets are exhausted, no candidate clears every gate, or replay fails.

## Verification Checklist

- [ ] Manifest frozen before optimization and bound by digest
- [ ] Hidden inputs and host grader structurally inaccessible to optimizer
- [ ] Baseline replayed through the same interface
- [ ] Every attempted candidate retained in append-only order
- [ ] Evidence IDs resolved before scoring
- [ ] Leakage/provenance checks completed
- [ ] Quality, latency, cost, and failures fully accounted
- [ ] Best eligible checkpoint selected by frozen rule
- [ ] Promotion/no-promotion receipt and rollback target preserved
- [ ] Clean replay matches the accepted checkpoint
