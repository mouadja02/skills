# Protocol reference

## Variants and what each isolates

| Variant | Content | Question it answers |
| --- | --- | --- |
| `full` | the canonical skill | the reference every difference is measured against |
| `minus_<section>` | full without one section | marginal cost of losing that section given the others |
| `only_<section>` | frontmatter, preamble and one section | stand-alone value; exposes redundancy |
| `placebo_<section>` | that section's body replaced by inert filler of the same word count | whether length or position alone explains a minus effect |
| `location_only` | frontmatter, preamble and one `## Location` section | how much of the effect is just telling the agent where to look |
| `no_skill` | nothing | headroom and normalised gain |

Every variant is derived from one canonical file by `skill_ablation.py variants`; the manifest stores the SHA-256 of each section, so any two arms differ by exactly the intended section. Frontmatter and the preamble (text before the first `##`) are kept in every arm and are not ablated. Headings inside fenced code blocks are not sections. Level-2 headings define sections; deeper headings stay inside their parent section.

Resources a skill links to are not copied by the tool. Copy them identically into every arm, or the variants differ in more than one way.

## Run log fields (`runs.jsonl`, one object per line, unknown keys rejected)

| Field | Type | Meaning |
| --- | --- | --- |
| `task` | string | a task id from the campaign |
| `condition` | string | a condition id from the campaign |
| `trial` | integer 1..`trials` | unique per task and condition |
| `passed` | boolean | the hidden oracle's verdict (not an integer) |
| `steps` | integer 0..`step_budget` | tool-call steps used |
| `first_target_edit_step` | integer 1..`steps` or null | step of the first edit to the file the reference fix modifies; null if never |
| `stuck` | boolean | the run hit the budget or looped without committing to an edit |
| `dead_end_calls` | integer >= 0 | commands that cannot succeed in this sandbox, such as a test run that collects no tests or a missing interpreter |
| `tokens` | integer or null | optional; the metric is analysed only if every run reports it |
| `tools` | list of strings | optional; checked against `tool_allowlist` |
| `failure_class` | enum or null | optional, failed runs only: `never_edited`, `edited_non_target`, `edited_target_unchecked`, `checked_incorrect` |

Derive `first_target_edit_step` and `dead_end_calls` by rule from the tool-call log, not by reading transcripts: the target file comes from the reference fix; a dead end is a command whose exit status and output show it could not have succeeded in this environment (command not found, no tests collected). Write the rule down in the campaign `notes` before the first run.

A task that never reaches an edit is censored at the step budget when computing `first_edit_share = first_edit_step / step_budget`, which understates its delay. The never-edited rate is reported beside it.

## Statistics

- Unit of analysis: the task. Trials of one task are correlated, so each task contributes one mean per condition and the paired difference against `full`.
- Test: exact two-sided sign-flip permutation over tasks with nonzero differences (all `2^n` sign patterns up to 16 informative tasks, seeded Monte Carlo above that). Arithmetic uses exact fractions, so ties compare exactly.
- Interval: percentile bootstrap resampling tasks, 95%, seeded.
- Multiplicity: Holm adjustment across the removal conditions, per metric. A task-level result on one metric among many is indicative until it replicates on another task set or model.
- Smallest attainable p with `n` informative tasks is `2 / 2^n`. With 5 informative tasks that is 0.0625, so no result can reach 0.05; with Holm over four sections you need at least 8 informative tasks. This is why 12 tasks cannot resolve small pass-rate effects yet can resolve a consistent trajectory shift.
- Normalised gain versus `no_skill` is `(pass_cond - pass_base) / (1 - pass_base)`; it is undefined (null) when the baseline is already perfect.

## Decision rules

Per removal condition, using the primary metrics after dropping any metric flagged uninformative:

- `keep`: some primary metric is worse without the section with Holm p below alpha.
- `rewrite_or_remove_candidate`: some primary metric is better without it with Holm p below alpha, and no metric is worse.
- `mixed`: both directions on different metrics.
- `trim_candidate`: no significant effect and every primary-metric 95% interval lies inside its declared equivalence margin. Confirm with the `only_` and placebo arms before deleting text.
- `inconclusive`: anything else. This is the most common honest answer.
- `not_rankable`: the design has blockers.

Pass rate is dropped from the primary set when the baseline pass rate is at or beyond the ceiling (default 0.95) or no task differs; a section cannot be called unneeded on pass rate when every arm passes everything.

## Design rules the report enforces

- At least `min_tasks` tasks (default 12) and `min_trials` trials per cell (default 6). These defaults are floors, not guarantees of power.
- Complete cells: every task and condition has exactly `trials` runs, otherwise analysis stops with exit 3 and lists the gaps.
- Environment fit: if the full skill makes dead-end calls at or above `dead_end_alert` per run, the sandbox does not support what the skill prescribes. Attribute nothing to sections until that is fixed.
- Allow-list: tool calls outside `tool_allowlist` are counted and reported, not excluded.
- Step budget: if some run first edits the target at the final step, the budget binds and delays are censored.

## What the motivating study found (one exploratory result)

Pasha et al. ablated four sections (procedure, examples, validation, recovery advice) of task-specific skills for two Claude models inside one coding harness, on 12 SWE-bench Lite issues and 12 purpose-built repositories with six trials per cell (1,728 runs). Their points that shaped the design rules above:

- Pass-rate differences from removing one section were at most 6.9 points, too small to resolve with 12 tasks; they estimated about 37 instances for 80% power.
- A trajectory metric, the step of the first edit to the target file, separated sections: removing procedure delayed it most (6.7% of the step budget, p < 0.001 pooled over four dataset-model cells), reportedly because procedure turns a located defect into a repair. That metric was chosen after inspecting the data, so treat the ranking as hypothesis-generating.
- An early version stated the fix location only in procedure; the apparent 19.4-point whole-skill gap was largely that confound.
- In one sandbox, 58-73% of test invocations prescribed by the skill were dead ends, which helped produce a null.
- Three trials rather than six shifted a single condition by up to 16.7 points.
- Four of 432 runs of one model used a tool outside the allow-list.

None of this says your skill behaves the same way. Re-measure.

## Campaign file

See `templates/campaign.json`. Unknown keys are rejected. `conditions` are `{id, kind}` pairs with kinds `full`, `minus`, `only`, `placebo`, `location_only`, `no_skill`, `other`; exactly the ids you list must appear in the logs. `primary_metrics` choose from `pass`, `first_edit_share`, `steps_share`, `stuck`, `dead_end_calls`, `tokens`; every primary metric needs a margin.

## Exit codes

| Code | Meaning |
| --- | --- |
| 0 | success (a non-rankable report is still exit 0 unless `--require-rankable`) |
| 2 | invalid input or I/O failure: bad JSON, unknown keys, CRLF, non-UTF-8, unterminated fence, one section, duplicate headings, NaN, wrong types |
| 3 | incomplete cells, canonical drift or tampered variant, unresolved commands, location confound with `--fail-on-confound`, or `--require-rankable` on a design that cannot be ranked |
