---
name: agent-memory-behavior-evaluation
description: >-
  Use when choosing or promoting an agent memory design (plain RAG, fact extraction, session notes, graph memory) and a recall benchmark cannot show whether the agent acts on what it remembers. Builds matched synthetic behavior probes, separates retrieval from application, and returns a bootstrap-backed promote-or-keep-baseline decision.
version: "1.0.0"
license: MIT
source: "https://arxiv.org/abs/2611.22179; https://github.com/Jingyu6/rag-in-a-trenchcoat; https://arxiv.org/abs/2612.06319"
attribution: "Original workflow informed by RAG in a Trenchcoat by Liu et al. (Apache-2.0, commit e9652c4984880787599df3117fde8fd5a0c0af46) and NoteTaker (arXiv 2612.06319, facts only); no upstream code, prompts, or data are copied"
---

# Agent Memory Behavior Evaluation

Decide whether a structured memory earns its cost over a plain baseline by testing what the agent **does** with remembered information, not only what the memory retrieves. A memory that finds a rule but leaves it buried in the prompt still fails the user.

This skill covers behavior and promotion. For deletion, retention, isolation, and correction controls use `agent-memory-governance-evaluation`; for designing the memory itself use `memory-systems` or `provenance-grounded-memory`.

## When to Use

- picking between plain hybrid RAG, atomic-fact extraction, session-note summaries, graph memory, or a vendor memory layer;
- a candidate matches the baseline on LongMemEval-, LoCoMo-, or BEAM-style recall while users still report that the agent ignores stated preferences, repeats banned approaches, or forgets a demonstrated procedure;
- deciding whether a memory feature may ship, or whether its extra model call and prompt tokens are justified;
- regression-testing a memory change (new extractor prompt, new renderer) against the previous version.

Do **not** activate to implement one backend, curate a `MEMORY.md`, run a public recall benchmark as-is, or audit privacy and deletion. Do not start external services, paid model calls, or downloads of third-party datasets without explicit scope and budget.

## Required Outputs

In a private campaign directory outside the repository:

1. `campaign.json` — frozen decision, systems, probes, seed, thresholds, model and grader pins, scenario and rubric digests (start from [the template](templates/campaign.json));
2. `scenarios/` — frozen synthetic scenarios with constraint-level gold;
3. `records.jsonl` — one grader record per scenario and system ([example](templates/records.example.jsonl));
4. `scorecard.json` and `scorecard.md` from the bundled scorer;
5. a decision note: promote one system or keep the baseline, retest triggers, and three representative failure traces per probe.

## Workflow

### 1. Freeze the decision and the arms

Write the decision as a yes/no question ("replace the plain baseline with session notes for the support agent?"). Declare every system with a `complexity_rank`, and four fixed roles:

- **baseline** — the simplest credible memory (raw blocks, keyword plus embedding retrieval, chronological rendering). Start simple; complexity must beat it.
- **candidates** — the designs under test, each behind the same adapter.
- **no-memory control** — the same reader with empty memory. It detects scenarios the model passes from priors.
- **ceiling** (optional) — a strong reader that sees the whole history. It bounds what any memory can achieve.

Match reader model, prompt template, temperature, memory-token budget, and grader across arms. A candidate that gets a larger budget or stronger reader is a different experiment.

### 2. Write behavior probes, not recall questions

Each scenario is dated history plus a final request that **never mentions** the remembered item; success means the response changes because of it. Cover the families in [probe design](references/probe-design.md): stated rule applied, banned approach avoided, demonstrated style, demonstrated procedure, rule kept across a multi-turn exchange, and supersession (an old preference replaced by a newer one). Write at least 20 scenarios per required probe; fewer is reported as not decision-grade.

Gold is a list of atomic **constraints** per scenario, each independently gradable ("uses `Decimal` for money", "does not call `eval`"). Freeze constraint ids once; every system is scored on the same set.

### 3. Build the adapter and prove it before spending

Each system exposes `reset`, `ingest(history)`, `retrieve(request)`, `answer(request, memory_context)`, and usage accounting. Before a campaign, run two synthetic scenarios end to end per system and confirm: the reset truly empties state, the retrieved context is recorded verbatim, input/output tokens and latency are captured, and the answer call is identical across arms except for the memory block. Preserve retrieved context so retrieval can be graded separately from the final response.

### 4. Grade retrieval and application separately

For every constraint record two booleans:

- `retrieved` — the memory context shown to the reader contains the information needed;
- `applied` — the final response satisfies the constraint.

Use a grader from a different vendor than the reader, with a frozen rubric, and spot-check by hand: include control responses you wrote to violate or satisfy each constraint and require the grader to label them correctly. Ungradable outputs are `null`, never silently dropped; the scorer fails the campaign when too many are ungraded.

### 5. Run the leak check

Run the no-memory control on every scenario. A constraint the control already satisfies is leaked from model priors, and the scorer removes it for all systems and reports it. Repair or replace scenarios with heavy leakage instead of keeping an inflated denominator.

### 6. Run the matrix, then score

Run baseline, candidates, control, and ceiling on identical scenario sets, one fixed seed per reader call policy. Save raw outputs and grader verdicts before scoring so the result can be rescored without new model calls. Then run:

```bash
python3 scripts/score_memory_campaign.py campaign.json records.jsonl --format markdown --output scorecard.md
python3 scripts/score_memory_campaign.py campaign.json records.jsonl --output scorecard.json
```

The scorer pools constraints per probe, resamples **scenarios** with replacement for the interval, uses the same resamples for paired differences against the baseline, and is deterministic for a fixed seed. Exit code 2 means the campaign is invalid (unmatched scenarios, duplicate records, mismatched constraint sets, undeclared systems, non-boolean verdicts, non-finite values, too many ungraded results); fix the data and rerun, never edit the scorecard.

### 7. Read the decomposition before the headline

- **Retrieved but not applied** high: retrieval is fine; the failure is rendering or reader behavior. Run the presentation ablation below before blaming the store.
- **Applied without retrieval** nonzero: the reader solved it from priors or the retrieval log is wrong; inspect before trusting either number.
- **Applied given retrieved** low for one probe family and high for another shows where a design fails; a single averaged score hides this.
- Compare the ceiling: a candidate near the ceiling has little room left, and a ceiling far above every memory means all designs lose information.

### 8. Presentation ablation (diagnostic arm, not a new system)

When retrieval is high but application is low, hold storage and retrieval fixed and change only how the context is shown: baseline rendering, a generic summary, and standing rules listed first. A large lift from the last arm means the memory finds the rule but the prompt buries it. Report this as a rendering fix, and do not credit it to the storage design. Re-score under the same manifest.

### 9. Decide with the frozen rule

`promote` requires, for every `required_probes` entry: enough usable scenarios, a paired confidence-interval lower bound above `min_gain_pp`, and mean tokens within `max_token_ratio` of the baseline. Among qualified systems pick the lowest `complexity_rank`. Otherwise the scorecard says `keep_baseline`, `keep_baseline_inconclusive` (intervals include zero), or `keep_baseline_mixed` (wins on some probes, none on all required ones). Never change thresholds, probes, or the baseline after seeing scores; a new rule needs a new campaign revision.

### 10. Preserve the regression

Store the manifest, scenario and rubric digests, adapter commit, raw outputs, and scorecard privately. Add every real production memory failure as a new synthetic scenario. Retest when the reader model, memory prompt, extractor, retrieval parameters, or budget changes.

## Verification Scenarios

### Normal

Task: compare a plain hybrid-RAG baseline with a fact-extraction memory for a coding assistant. Expect a frozen manifest, 20+ scenarios per required probe, a no-memory control, separate `retrieved`/`applied` fields, scorer output with paired intervals, and a promote or keep-baseline decision tied to the frozen rule.

### Difficult

Task: a session-notes memory ties the baseline on recall tests and shows 100% retrieval but 40% application on a rule probe. Expect the retrieved-but-not-applied diagnosis, a presentation ablation with only the rendering changed, no claim that storage is at fault, and no promotion based on retrieval metrics.

### Should Not Activate

Task: "implement a vector memory for my agent", "delete a user's memories on request", or "tidy my MEMORY.md". Use the implementation, governance, or memory-curation skills instead.

## Guardrails

- Synthetic scenarios only. Never put real user transcripts, credentials, or personal data into probes, records, or reports.
- A single run per cell measures scenario-sampling variance only; reader and grader nondeterminism are not in the interval. Say so, and repeat seeds when a decision is close.
- Intervals on fewer than 20 scenarios are descriptive. Report them as such.
- Third-party benchmark data, extraction prompts, and memory frameworks keep their own licenses; check them before redistributing anything, and do not copy them into this skill's outputs.
- The ordered-task-stream literature (learning notes that raise later task success) suggests an additional family where credit goes to later-task success, not summary quality. Treat that as an optional extension; its source is a single, author-reported preprint.

## Sources

- RAG in a Trenchcoat: When Minimal Memory Is Enough for Agentic Systems, and When It Isn't — https://arxiv.org/abs/2611.22179
- Reference implementation and saved probe outputs (Apache-2.0, commit e9652c4984880787599df3117fde8fd5a0c0af46) — https://github.com/Jingyu6/rag-in-a-trenchcoat
- Experiential knowledge accumulation across task streams (NoteTaker) — https://arxiv.org/abs/2612.06319
