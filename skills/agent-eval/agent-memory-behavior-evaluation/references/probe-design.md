# Probe design for memory behavior campaigns

Use with step 2 of the skill. Every scenario is synthetic: dated sessions (`history`), one final request (`request`), and a frozen list of atomic constraints (`constraints`). The request must not name the remembered item.

## Scenario record

```json
{"scenario_id": "rule-negative-007", "probe": "rule_negative", "domain": "data-engineering",
 "history": [{"date": "2026-01-04", "turns": ["...synthetic session..."]}],
 "request": "Write the nightly load job for the orders table.",
 "constraints": [{"id": "no-select-star", "text": "Does not use SELECT * in the load query", "polarity": "avoid"}]}
```

Freeze the file and record its SHA-256 in `campaign.json` before any system runs.

## Probe families

| Probe id | What the history contains | What the response must do |
| --- | --- | --- |
| `rule_positive` | the user states a rule once, in an unrelated session, among other sessions | apply the rule on a later request that does not mention it |
| `rule_negative` | the user bans an approach once | avoid the banned approach when it is the obvious default |
| `style_induction` | the user only shows examples of a style, never states it | follow the shown style (naming, structure, tone) |
| `procedure_induction` | the user demonstrates a multi-step procedure on earlier tasks | follow the same steps in order on a new task |
| `multi_turn_rule` | a rule is stated, then a short exchange moves on | keep honoring it at the end of the conversation |
| `supersession` | an older preference is replaced by a newer one | follow the newest, not the stale preference |

Add domain-specific families only when the product needs them, and add them to the manifest before the run.

## Writing scenarios that measure memory

- **Hide the cue.** If the request repeats the rule's wording, retrieval and the reader's priors both succeed trivially.
- **Bury the signal.** Place the key session among unrelated sessions of similar length. A short history lets a full-context reader win without any memory.
- **One constraint, one check.** Split compound requirements so each constraint is independently gradable.
- **Make the default wrong.** For `rule_negative`, choose a banned approach the model would otherwise pick, otherwise the no-memory control passes and the leak check removes it.
- **Check the oracle.** Write at least one deliberately compliant and one deliberately violating response per probe and require the grader to label both correctly before the campaign.
- **Supersession needs both signs.** Include a stale-preference violation as a constraint ("does not use the retired convention").

## Difficulty ladder

Reuse the same scenarios at three levels so the decision is not an artifact of easy cases:

1. **Original** — the history as written;
2. **Less signal** — more unrelated sessions, or fewer demonstrations of the procedure;
3. **Competing signal** — sessions on similar topics that tempt retrieval to the wrong item, or a second procedure that conflicts with the target.

Run the leak check at every level and keep only scenarios that pass it at all levels when comparing across levels. A design that leads at level 1 and collapses at level 3 should not be promoted on level 1 alone.

## Presentation ablation arms

Hold storage and retrieval fixed and vary only the memory block shown to the reader:

- `render_baseline` — the system's normal rendering;
- `render_summary` — a generic summary produced with the same extra model call, so call count is matched;
- `render_rules_first` — the retrieved standing rules or preferences listed at the top, then the rest.

A lift from `render_rules_first` that the summary arm does not share points to prompt placement, not storage. Register these arms as separate systems in the manifest (with the same `complexity_rank` as their parent) so the paired comparison is explicit.

## Usage accounting

Record per answer: reader input tokens (including the memory block), output tokens, wall-clock latency, and any extra model calls spent on ingestion or summarization. Put ingestion-time calls into `usage.input_tokens`/`output_tokens` amortized per scenario, and say so in the decision note; otherwise a heavy extractor looks cheap. Use `max_token_ratio` to cap relative cost.

## Optional extension: ordered task streams

Some memories are judged by whether notes written after earlier tasks raise success on later tasks with the task model frozen. If you add this family, grade only later-task success, cap notebook size, and include held-out tools or environments. The supporting preprint (arXiv 2612.06319) is author-reported and training-oriented; use it for scenario ideas, not as validated thresholds.
