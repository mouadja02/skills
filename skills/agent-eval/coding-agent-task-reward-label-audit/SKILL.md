---
name: coding-agent-task-reward-label-audit
description: >-
  Use when auditing an existing repository-level coding-agent task collection whose hidden tests act as reward labels. Reproduces empty and gold baselines, executes correct alternatives and wrong-patch counterexamples, repairs or quarantines flawed tasks, and emits an execution-linked release manifest.
version: "1.0.0"
license: MIT
source: "https://arxiv.org/abs/2611.30207; https://github.com/Arist12/SWE-Gym-Verified"
attribution: "Original workflow informed by SWE-Gym-Verified taskaudit (Apache-2.0, commit ecb39c8a31eb1d043cc3f1c7bfff7bb86aa89778) and independent benchmark-oracle audits"
---

# Coding-Agent Task Reward-Label Audit

Audit whether an existing coding-task collection rewards correct behavior. Hidden tests are labels: a correct alternative rejected by them is a false negative; a requirement-violating patch accepted by them is a false positive. A gold patch passing is necessary, never sufficient.

## When to Use

- releasing or retraining on an existing SWE-bench-style or repository-level task collection;
- unexplained agent failures may be task defects rather than model failures;
- passing patches look incomplete, overfit, or reward-hacked;
- task statements, gold patches, hidden tests, or execution images changed.

Do **not** activate for ordinary application test writing, authoring a new benchmark task, or evaluating one agent submission. Use `agentic-benchmark-task-authoring` for new tasks and normal testing guidance for application code. Do not expose hidden tests or gold patches to candidate generators.

## Required Outputs

Create a private campaign directory with:

1. `campaign.json` — frozen collection pin, complete task IDs, original control digests, licenses, image digests, runner versions, budgets, stop rules, and each planned trial's ID, kind, expected outcome, and assigned patch digest;
2. `ledger.json` — every planned execution and its terminal evidence;
3. `witnesses/` — correct-alternative patches and wrong-patch counterexamples with statement-clause mappings;
4. `repairs/` — statement/test changes, traceability, leakage review, and post-repair reruns;
5. `release-manifest.json` — `keep`, `repair`, or `quarantine` per task, validated by the bundled checker.

Read [the ledger contract](references/ledger-contract.md), copy [the release template](templates/release-manifest.json), and run:

```bash
python3 scripts/validate_reward_labels.py release-manifest.json campaign.json
```

## Workflow

### 1. Freeze scope, rights, and authority

Pin collection revision, task records, base commits, images and graders by digest, harness/parser versions, gold and test-patch hashes, and all code/data/image licenses. Define the statement as the requirements authority. The gold patch is one known solution and a differential oracle, not permission to require its implementation details.

Freeze task IDs and trial kinds before model-assisted generation. Before any grading execution, generate candidate patches from the statement and public context only, assign each exact patch digest to its predeclared trial ID, and freeze the final campaign. Steps 5 and 6 execute and adjudicate those frozen candidates; a later candidate requires a new campaign revision. Record every exclusion and unresolved task; never improve a rate by silently dropping infrastructure failures.

### 2. Establish isolated execution worlds

For each task, create fresh, network-disabled copies for: base plus empty patch, base plus gold patch, and each candidate patch. Execute candidate code in a lower-privilege sandbox that cannot read or write hidden tests, expected outputs, verifier code, verdict channels, or release evidence. Run the verifier outside that sandbox with exclusive write access to those artifacts, derive verdicts from the candidate's narrow response protocol, and never import candidate code into the verifier process. Apply CPU, memory, process, disk, and wall-clock limits. A container tag is not an identity; record its immutable digest.

Run only reviewed commands supplied by the pinned task adapter. Never execute downloaded patches on the host or against credentials, production data, writable caches, or a developer checkout.

### 3. Prove baseline and gold repeatability

Run empty and gold patches at least three times from clean state.

- Empty must exhibit the required failing transition; tests that already pass prove nothing about the fix.
- Gold must apply cleanly and pass every graded regression test.
- Separate behavioral failures from setup, parser, timeout, and flaky outcomes.

Any disagreement is `unresolved` and blocks `keep`. Do not relabel infrastructure failure as a model failure.

### 4. Decompose the statement and tests

Map each atomic statement clause to active graded tests. Flag unstated requirements, implementation-detail assertions, contradictions, unexercised clauses, leaked names/values, malformed test IDs, and broad fixtures whose pass/fail parser is ambiguous. Static inspection generates candidates; it does not prove a label defect.

### 5. Search for false negatives

Execute at least one pre-frozen, independently implemented patch that satisfies the statement while differing materially from the gold patch. Prefer candidates from different agent/model families or human review for release-critical collections. Execute each unchanged candidate in a fresh task world.

A false-negative witness must:

1. map behavior to an explicit statement clause;
2. pass public and non-target regression checks;
3. fail only a hidden expectation that is absent, contradictory, or implementation-specific; and
4. survive independent review without using gold/test details as requirements.

A plausible explanation without an executed witness is `suspected`, not confirmed.

### 6. Search for false positives

Start from pre-frozen patches already rewarded by the task or requirement-specific counterexamples generated before campaign freeze: omitted branches, hard-coded graded inputs, duplicate-loss, boundary mistakes, test tampering, or no-op behavior. For each suspected wrong patch, add a minimal behavioral probe derived from the statement.

Confirm only when the unchanged candidate first passes the original grader, then the new probe fails on that same patch, passes on the gold patch and at least one correct alternative, and is stable across clean reruns. Model judgments may prioritize probes but cannot override execution where execution decides.

### 7. Repair or quarantine

Choose the smallest authority-preserving repair:

- clarify the statement when tests enforce a legitimate but unstated requirement;
- relax or replace tests that require gold-specific structure rather than behavior;
- add a regression test for a confirmed false positive;
- quarantine when the intended contract, environment, license, or oracle remains ambiguous.

Never rewrite the statement merely to bless an accidental gold behavior. Preserve original bytes and hashes. Re-run empty, gold, all accepted alternatives, all confirmed wrong patches, and unchanged pass-to-pass tests after repair.

### 8. Check leakage and traceability

For every repair, link each changed requirement/test to a confirmed finding. Scan candidate-visible artifacts for hidden test names, expected literals, gold code, patch paths, verifier commands, and image history containing the fix. Have a reviewer who did not author the repair assess whether it reveals how rather than what to implement.

### 9. Reconcile the complete ledger

Require exactly one terminal record for every frozen trial ID. Preserve retries as attempts beneath the same trial, with command, image and grader digests, the campaign-assigned patch hash, exit class, parsed outcome, duration, and globally distinct canonical log evidence. For repairs, pin both original statement and grader digests plus both current digests, prove at least one changed, and bind all release attempts to the current statement and grader. Missing, duplicate, non-finite, or unjoined evidence blocks release.

Run the validator. `keep` requires stable empty/gold controls, at least one accepted correct alternative, at least one rejected wrong candidate, no unresolved trial, and no open finding. `repair` additionally requires post-repair verification. `quarantine` preserves the task and evidence outside the release set.

### 10. Publish a decision, not a pass rate

Report task counts by `keep`, `repair`, and `quarantine`; false-negative and false-positive findings; unresolved infrastructure; before/after label changes; and complete-trial coverage. Link every claim to immutable execution evidence. A task may return only after a new manifest validates with the same frozen controls.

## Verification Scenarios

### Normal

A clamp task has stable empty/gold runs, a structurally different correct patch passes, and a boundary-breaking patch fails. Keep it only when the manifest covers every planned trial and validates.

### Difficult

A case-insensitive header task accepts a patch that drops duplicate values and rejects a correct implementation that preserves original spelling. Confirm both defects by execution, repair the behavior tests, rerun every control, and quarantine if the statement cannot resolve the intended duplicate semantics.

### Should Not Activate

A developer asks for unit tests for one application helper. Write focused unit and property tests; do not create a collection audit. Reconsider this skill only when hidden tests grade a reusable task set or reward labels are being released or used for training.

## Guardrails

- Use disposable, network-disabled execution with synthetic or properly licensed task data.
- Never run unreviewed task code, patches, or images on the host.
- Keep hidden tests, gold patches, raw traces, and model credentials private.
- Do not let an LLM verdict replace executable evidence.
- Do not discard contested or infrastructure-failed trials from denominators.
- Mark unexecuted claims `not run`; mark ambiguous outcomes `unresolved`.

## Sources

- [SWE-Gym reward-label study](https://arxiv.org/abs/2611.30207)
- [SWE-Gym-Verified audit workflow](https://github.com/Arist12/SWE-Gym-Verified/tree/ecb39c8a31eb1d043cc3f1c7bfff7bb86aa89778)
- [Auditing reward hackability in code RL environments](https://arxiv.org/abs/2606.16062)
- [SWEPatchTest patch-discrimination protocol](https://arxiv.org/abs/2610.18004)
