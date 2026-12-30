# Protocol reference

Read before freezing a campaign. All thresholds and margins are decisions for you to justify before the run, not recommended defaults.

## Frozen manifest (`matrix.json`)

| Field | Meaning |
|---|---|
| `campaign_id`, `frozen_at` | identity and freeze time; commit the file (or its hash) before the first run |
| `alpha`, `seed`, `bootstrap_draws`, `max_exact_flips` (<=22), `mc_flips` | error rate, RNG seed, bootstrap size, largest exact sign-flip enumeration, Monte Carlo size above it |
| `rounds`, `min_completed_rounds` | planned rounds per cell and how many must complete (not `infra_error`) for a task to be analysed |
| `max_infra_rate` | per-arm share of runs that may end in `infra_error` before the campaign is blocked |
| `verifier` | `{id, sha256}` of the official verifier / task image set |
| `harnesses[]` | `{id, version, config_sha256, factors{prompt,tools,context,timeouts,...}}`; factor digests exist so an ablation can prove it changed one thing |
| `models[]` | `{id, tier}`; tiers are labels you chose (for example `frontier`, `small`) |
| `tasks[]`, `task_defects[]` | all task ids; defects `{task, reason}` are dropped from every arm and listed in the report |
| `price_table` | `{as_of, currency, per_million_tokens{model:{input,cache_read,cache_write,output}}}`; one dated table for every arm |
| `audit_controls` | `{positive_control_caught, negative_control_passed, reviewer}`; both flags must be true |
| `ablations[]` | `{id, base, variant, factor}`; variant differs from base only in `factor` |
| `comparisons[]` | `{id, model, a, b, kind: difference or equivalence, margin (equivalence), family}` |
| `interactions[]` | `{id, a, b, models: [m1, m2]}`: does the a-minus-b effect differ between models |
| `retest_triggers[]` | events that expire the decision |

`family` groups the difference comparisons that Holm adjusts together (default `main`). Declare a family per model, or one family for the whole campaign when you want the stricter correction. Decide this before the run.

## Run ledger (`runs.jsonl`)

One JSON object per line, exactly one row per `(harness, model, task, round)` for every included task:

```json
{"harness":"bash_loop","model":"frontier-x","task":"t01","round":1,"outcome":"pass","audit":"clean",
 "harness_config_sha256":"<64 hex, must equal the manifest>","token_source":"proxy",
 "input_tokens":41000,"cache_read_tokens":250000,"cache_write_tokens":9000,"output_tokens":7000,
 "duration_s":412.5,"wait_s":6.0}
```

- `outcome`: `pass`, `fail`, `infra_error`. `audit`: `clean`, `cheat`, `not_audited` (or null on non-passes). A pass needs `clean` or `cheat`.
- `input_tokens` is uncached input only; cache read/write are separate columns because they are priced differently.
- `token_source`: `proxy` (recounted from captured bodies) or `harness` (self-reported; a lower bound).
- Rows for `task_defects` tasks are accepted and ignored, so a defect found after the run does not force a rewrite of the ledger.
- Non-finite numbers, negative counts, booleans as numbers and unknown identifiers are rejected, not coerced.

## Why each rule exists

- **Task as the unit.** Rounds of one task share its difficulty; 180 runs from 60 tasks are 60 observations of the harness difference. The scorer averages rounds within a task first and resamples tasks, then rounds.
- **Exact sign-flip over a t-test.** Per-task differences are small multiples of 1/rounds with many ties; the sign-flip test needs no normality and exposes `min_attainable_p`. With four non-zero task differences the smallest two-sided p is 2/16 = 0.125, so no outcome could be significant at 0.05.
- **Holm.** Comparing three harnesses pairwise per model multiplies chances of a false win; Holm is uniformly more powerful than Bonferroni and needs no independence assumption.
- **Equivalence with a margin.** "Not significantly different" at 16 tasks often means a wide interval. Equivalence needs the (1-2alpha) interval entirely inside +/- margin, with a margin that is meaningful for the decision (you will accept a harness this much worse in exchange for what).
- **Interaction.** Harness A beating B on a frontier model and losing on a small one is a statement about the difference of differences. Two separate p-values (one significant, one not) do not establish it.
- **Proxy metering and one price table.** Harness counters omit retries, cache writes or subagent calls, and different tools bill the cache differently; cost per success is only comparable when every arm is recounted the same way.
- **Audit first.** A harness that edits tests or fetches the reference solution looks excellent on pass rate. The audit must have caught a planted cheat before its `clean` verdicts mean anything.
- **Infra errors out of the denominator.** A rate-limited run says nothing about the harness. A high infra rate in one arm means the arm was not measured under the same conditions.

## Choosing sample sizes

Run the scorer on a pilot with the real manifest to read `min_attainable_p` and interval widths. At roughly 40 tasks the interval for a paired pass-rate difference is often 10-15 points wide; to claim equivalence inside +/- 5 points you need many more tasks. Add tasks before rounds; two or three rounds per task are enough to estimate within-task noise.

## Ablations

Change one factor of the winning harness at a time (system prompt, tool set, context management, timeouts) and keep the rest digest-identical. Declare the variant under `ablations` and a difference comparison against the base. Count behaviours in transcripts (polling loops, early stops, timeouts hit, false refusals) to explain an effect, labelled as exploratory. Confirm a suspected cause on tasks not used to generate it.

## Decision rule implemented by the scorer

For each model, with ablation variants excluded: the harness with the highest mean task pass rate is `best`. Every other harness must be either separated from `best` by a declared difference comparison with Holm p below alpha and `best` ahead, or shown equivalent by a declared equivalence comparison. All separated gives `decided`. Otherwise, if all remaining are equivalent and cost is comparable (every arm metered at the proxy), the cheapest cost per success among `best` and its equivalents gives `decided_on_cost`. Anything else is `no_decision` with the unresolved harnesses listed. If your real rule is different (for example a latency ceiling), write it into the frozen manifest notes and apply it to the report by hand; do not tune the scorer after the data are in.

## Source caveats

- Freehand (arXiv 2612.02442) is authored by the team that built the minimal harness it favours; its settings (no streaming, fixed pricing, API-key auth) are documented in the MIT-licensed repository at the pinned commit.
- The independent studies (8090 Research, the MiniMax Terminal-Bench study, OpenBench) are blog-scale analyses, not peer-reviewed. They are cited for the pitfalls they report: metering gaps, cache accounting, rate limits, task defects and cheating, contaminated operator config, model-dependent rankings.
