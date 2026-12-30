---
name: agent-harness-pairing-benchmark
description: >-
  Use when you must decide which agent harness (a vendor's first-party CLI, a third-party harness, or a minimal bash loop) to run for a given model tier and workload, or whether a harness's advantage survives a model change. Freezes a matched model x harness x task matrix, meters every request, audits passes for cheating, tests task-level paired differences with multiplicity control and equivalence margins, tests whether the ranking depends on the model, attributes causes with single-variable ablations, and emits a digest-bound pairing decision with retest triggers. Includes a stdlib ledger validator and scorer. Not for choosing a model, designing harness architecture, benchmarking one harness, or a one-off qualitative comparison.
version: "1.0.0"
license: MIT
source: "https://arxiv.org/abs/2612.02442; https://github.com/microsoft/FreeHand; https://www.8090.ai/research/same-model-different-harness; https://efraingaray.com/en/blog/arneses-agentes-minimax-terminal-bench; https://minghinmatthewlam.github.io/openbench/analysis-2026-07.html"
attribution: "Original workflow synthesized from the Freehand paper (arXiv 2612.02442, 'Freehand: The Bitter Lesson Comes to Agent Harnesses', v1 abstract and MIT-licensed microsoft/FreeHand commit 06343fe89fb088929df4e2b073fd218ffb30b747, factual benchmark settings only) and three independent public matched-harness studies (8090 Research, a MiniMax Terminal-Bench harness study, OpenBench). The ledger format, scorer, statistics layout, decision rule and fixtures are independent and synthetic; no upstream code, prompts, data or prices are copied. Findings quoted from those sources are theirs, single-source and not reproduced locally."
---

# Agent Harness-Model Pairing Benchmark

Harness choice moves agent results by tens of points and the best harness can reverse with the model: the Freehand paper reports a minimal shell harness beating every first-party harness with three frontier model families while the first-party harnesses win again with lower-tier models, and independent studies report the same pairing dependence. A leaderboard row, or one run per cell, cannot support a pairing decision. This skill turns the comparison into a frozen matrix, a validated run ledger and a decision record that states what was and was not shown.

Treat all published numbers as single-source claims from the authors who built the harness being praised. They motivate the method; they are not priors for your tasks.

## When to Use

- Choosing a harness for a model tier, or re-checking a pairing after a model release, harness version bump or price change.
- Deciding whether a third-party or minimal harness can replace the first-party one at lower cost.
- Claiming that a harness helps on one tier and hurts on another.

Do **not** activate for choosing a model for a product (`llm-cost-optimization`), designing or auditing harness components (`harness-scaling`, `agent-harness-audit`), measuring one agent on process metrics (`harness-benchmarking`, `agentic-eval`), writing benchmark tasks (`agentic-benchmark-task-authoring`), or an informal side-by-side that will not drive a decision.

## Safety Boundaries

- Running harnesses spends money and executes model-written code. Get an explicit spend cap, use disposable containers or VMs, and give each arm a clean HOME with only its own credentials. Never put keys, proxies' auth headers or private prompts in a manifest, ledger or report.
- A logging proxy sees prompts and tool output. Keep captures private, redact before sharing, and delete on schedule.
- Do not run an unreviewed third-party harness or task suite; read its install and entry scripts first. A benchmark suite keeps its own license and terms.
- The bundled scorer reads two local files and makes no network or model calls.

## Procedure

1. **Freeze the matrix** before any run. Copy [templates/matrix.json](templates/matrix.json) and fill it from [references/protocol.md](references/protocol.md): models and tiers, harnesses with exact versions and per-factor config digests (prompt, tools, context, timeouts), the task list and the official verifier digest, rounds per cell, the dated price table, retest triggers, `alpha`, seed, and **every comparison you will make** (difference, equivalence with a margin, model interactions). Comparisons added after seeing results do not count. Thresholds are placeholders to justify, not defaults.
2. **Pin the arms.** Same tasks, verifier, container image, CPU, memory, wall-clock and token caps for every cell; same sampling and reasoning settings where the harness allows; one pinned version per harness. Run each arm in its own disposable workdir with a clean HOME so operator skills, rules and memory cannot leak in. Rotate arm order per task, or run arms in lockstep, so provider load and time of day do not line up with one arm.
3. **Meter at the API boundary.** Route every request through a logging proxy and recount uncached input, cache read, cache write and output tokens from the saved bodies. Price all arms from one dated table. Harness-reported counters are a lower bound unless reconciled to the proxy; mark them `token_source: "harness"` and the scorer will refuse a cost tie-break. Record `wait_s` (rate-limit and 5xx backoff) so net time excludes it.
4. **Run, then write the ledger.** One JSONL row per run (fields in the protocol reference): `outcome` is `pass`, `fail`, or `infra_error`. Container, proxy and API failures that stopped the verifier from judging the agent are `infra_error`, never `fail`; a task is analysable only with `min_completed_rounds` completed rounds in every arm.
5. **Audit every pass** before scoring: a deterministic sweep for verifier or test tampering and solution download, then a blind rubric review. Validate the reviewer first on a planted cheating transcript and a planted clean one and record both in `audit_controls`; the scorer blocks on an untrusted audit. A `cheat` verdict rescores the run as a fail and is reported. Apply the task-defect rule identically to every arm and list excluded tasks in `task_defects`.
6. **Validate before reading any number.**
   ```bash
   python3 scripts/pairing_decision.py score --manifest matrix.json --runs runs.jsonl --check-only
   ```
   Exit 3 with a `blockers` list means the evidence is incomplete, confounded or untrusted (missing or duplicate runs, config digest mismatch, unaudited passes, infra rate above threshold, untrusted audit, multi-factor ablation, malformed comparisons). Repair the data or the run and rerun; never relax a threshold after seeing results. Exit 2 is invalid input or I/O failure.
7. **Score.**
   ```bash
   python3 scripts/pairing_decision.py score --manifest matrix.json --runs runs.jsonl \
     --format md --out pairing-report.md --fail-on-no-decision
   ```
   The unit of analysis is the **task**: rounds are aggregated within a task and never pooled as independent trials. For each declared comparison the report gives the paired mean difference, a hierarchical bootstrap interval (tasks, then rounds), an exact sign-flip p-value (seeded Monte Carlo above `max_exact_flips` non-zero tasks), Holm adjustment inside each declared family, and an `underpowered` flag when the smallest attainable p already exceeds alpha. Equivalence uses the declared margin and a 1-2alpha interval (TOST); non-significance is never equivalence.
8. **Read the interaction.** A claim that the ranking differs between model tiers needs the difference-in-differences interval and its Holm p, not two separate significance results. `sign_reversal` marks a reversed effect direction.
9. **Attribute causes with ablations.** For the surprising winner, add a variant arm that changes exactly one factor of the base harness and declare it under `ablations`; the scorer blocks if the factor digests differ in any other factor. Ablation variants are analysed but never recommended.
10. **Write the decision.** The record gives, per model, one of `decided` (best harness separated from every alternative), `decided_on_cost` (the rest shown equivalent; lowest cost per success), or `no_decision` (the unresolved harnesses and why). It carries the manifest and ledger digests, excluded tasks, price-table date, retest triggers and its own sha256. Report effect sizes with intervals, cost per success with its metering basis, infra and cheat counts, and the limits below. If any model has `no_decision`, say what extra tasks or rounds would resolve it rather than picking a winner.

## Reading the result

- `a_better` / `b_better`: separated after Holm. `not_separated`: the data do not distinguish them, which is neither a tie nor equivalence. `underpowered`: no outcome of this task set could reach alpha; add tasks, not rounds.
- Adding rounds shrinks within-task noise but not task sampling error; the interval and p only tighten much with more tasks.
- A harness that wins by spending several times the tokens is a different finding from one that wins at equal cost; read cost per success and net time next to pass rate.
- Cost per success uses spend on completed runs over valid passes. Infra-error spend is reported separately and excluded.

## Limits to state in every report

- Findings hold for this task suite, verifier, date, model snapshot and harness versions; the record's retest triggers say when to rerun.
- The scorer proves ledger consistency and computes statistics; it cannot prove that the proxy captured every request, that containers were isolated, or that the audit reviewer was right.
- Bootstrap and sign-flip cover task sampling; they ignore dependence between tasks drawn from one repository or generator.
- Public rankings of harnesses or models are not substitutes for your own matrix.

## Verification

```bash
cd skills/agent-eval/agent-harness-pairing-benchmark
PYTHONDONTWRITEBYTECODE=1 python3 tests/test_pairing_decision.py
python3 scripts/pairing_decision.py score --manifest tests/fixtures/example/matrix.json --runs tests/fixtures/example/runs.jsonl --format md
```

The example is synthetic: on one model a minimal loop wins decisively, on the other the first-party and third-party harnesses are shown equivalent and the cheaper one is chosen, and the interaction test reports a reversal. Its numbers carry no information about any real harness.
