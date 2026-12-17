# Protocol reference: screen-state sensitivity

## Statistic

For input *i*, sample `n` actions under the original context and `n` under the swapped context (same instruction, same ground-truth history, same prompt template; only the current screenshot differs).

- `K_oo(i)`, `K_ss(i)`: fraction of coinciding action pairs within the original / within the swapped samples (`n(n-1)/2` pairs each).
- `K_os(i)`: fraction of coinciding pairs across the two sets (`n*n` pairs).
- `SSI = 1 - 2 * sum_i K_os(i) / sum_i (K_oo(i) + K_ss(i))`.

If the two screens produce the same action distribution, expected cross agreement equals expected within agreement and SSI is 0, however random the agent is. If the actions never coincide across screens, SSI is 1. Input-level indices are only defined when `K_oo + K_ss > 0`; an input where every sample differs contributes nothing to the pooled sums and is counted as `undefined_inputs`.

Interval: bootstrap over trajectories (resample whole trajectories with replacement, recompute the pooled sums), percentile 2.5 and 97.5, seeded per scope. The scorer returns no interval if fewer than 90% of draws are defined.

The definition and the 8-samples, temperature 1.0, top-p 0.9 default come from the CUASense protocol. This skill does not require those exact values; it requires that they are frozen and that comparisons use identical settings.

## Action equivalence (freeze in `campaign.equivalence`)

- Types must match. Pointer actions are `click`, `double_click`, `right_click`, `middle_click`, `triple_click`, `mouse_move`, `drag`, `mouse_down`, `mouse_up`; others are `type`, `key`, `scroll`, `hscroll`, `wait`, `terminate`.
- Pointer: normalized coordinates in [0, 1]. Two points coincide when their Euclidean distance is `<= pointer_tolerance` (default 0.0141, about 1% of the screen diagonal in CUASense), or, when `use_target_box` is true and the pair has a `target_box` `[x, y, w, h]`, when both lie inside the box. Use the box only if it is the recorded target of the original action; it is not a correctness check on the swapped screen.
- Text (`type`, `terminate`): whitespace-collapsed, case-folded, edit similarity `1 - distance / longest >= text_similarity`; two empty strings coincide.
- `key`: split on `+` or take the list, strip quotes and brackets, case-fold, compare as an ordered sequence.
- `scroll` / `hscroll`: only the sign of the amount.
- Anything the adapter cannot parse is `status: "unparsed"`, never an invented action. Unparsed samples are excluded from agreement; an input with fewer than two parsed samples in either arm is excluded and listed.

## Pair kinds and review rules

| kind | screenshots | `edit_review.state_changing` | expected SSI |
|---|---|---|---|
| `state_change` | differ | must be `true` | high |
| `null_control` | identical digest | not required | about 0 |
| `cosmetic_control` | differ | must be `false` | about 0 |

Rules enforced per pair: instruction digest equal across arms, history digest equal across arms, screenshot digest differs (or is identical for the null control), and the review flag matches the kind. A violating pair is listed under `invalid_pairs` and excluded; the run is untrusted (exit 3).

Good edits: the previous screenshot (as if the last action had no effect) with unrelated regions such as the pointer and clock kept from the current frame; one element swapped for another state of the same element from another frame, or removed. Track the edited-pixel fraction as a stratum (`area_bin`) so tiny edits are not pooled with whole-screen swaps. CUASense reports `screen` and `element` levels and six area bins; use your own strata names, they are free strings.

## Ledger formats (JSON Lines unless noted)

`campaign.json`: see [the template](../templates/campaign.json). Required: `campaign_id`, `policy.id`, `sampling.{n>=2,temperature,top_p}`, `bootstrap.{draws>=100,seed}`, `equivalence.{pointer_tolerance,text_similarity,use_target_box}`, `strata` (list of pair fields), `min_trajectories_per_stratum`, `thresholds.{min_ssi,max_control_ssi,max_unparsed_rate}`; optional `thresholds.min_task_success`, `top_insensitive`.

`pairs.jsonl`, one object per pair:

```json
{"pair_id": "p-001", "trajectory": "traj-17", "step": 4, "kind": "state_change",
 "level": "element", "area_bin": "<2%",
 "target_box": [0.40, 0.10, 0.10, 0.05],
 "edit_review": {"state_changing": true, "reviewer": "rev-a", "rationale": "submit button replaced by its disabled state"},
 "original": {"instruction_sha256": "...", "history_sha256": "...", "screenshot_sha256": "..."},
 "swapped":  {"instruction_sha256": "...", "history_sha256": "...", "screenshot_sha256": "..."}}
```

`responses.jsonl`, one object per sample; exactly `n` per pair and arm, `sample_index` in `[0, n)`, no duplicates:

```json
{"pair_id": "p-001", "arm": "swapped", "sample_index": 3, "status": "ok",
 "context": {"instruction_sha256": "...", "history_sha256": "...", "screenshot_sha256": "..."},
 "action": {"type": "click", "point": [0.412, 0.118], "value": null}}
```

`context` carries the digests of what was actually sent to the model; they must equal the pair's arm digests, which catches an adapter that reused a cached frame. `run.json` holds `campaign_id`, `policy.{id,version}` and `sampling.{n,temperature,top_p}` as actually run; any difference from the campaign is a `protocol_deviation`. Optional `task_success.json`: `{"metric", "value", "n", "source"}` plus optional `ci95`, taken from an independent, isolated task benchmark.

## Choosing thresholds

Set them from pilots and the decision at stake, and write down why before the real run: `max_control_ssi` from the null-control SSI of a pilot on the same agent (upper bound with margin), `min_ssi` from the lowest sensitivity you would accept as "uses the screen" for this workload, `max_unparsed_rate` from how much missing data you can tolerate before the index stops representing the agent. The CUASense paper reports an index of 54.7 before and 63.0 after the authors' training for Qwen3.5-9B (0 to 100 scale); treat such numbers as context, not targets, because pairs, strata and equivalence rules differ.

## Limits to state in every report

- The measured quantity is dependence of the sampled action on the screen under a specific edit set; it says nothing about whether the action is right.
- Intervals cover trajectory sampling only, not model, prompt, seed or edit-construction variance. Repeat with a second edit set before drawing a strong claim.
- Edits built from real pixels of the same trajectory can still change several things at once; keep the reviewers' rationale with the pair.
- With fixed ground-truth history the setting is teacher-forced; sensitivity along the agent's own trajectory can differ.

## Evidence sources used to write this skill

- Yang, Jeon, Baek, Shin, "Grounded Policy Learning for Computer Use Agents", arXiv 2612.04357: motivates screen-conditioned versus merely plausible actions and introduces the Screen Sensitivity Index.
- CUASense dataset card (huggingface.co/datasets/yanghs1018/CUASense, MIT): pair construction, edit levels, area bins, the 8-sample protocol, and the index formula.
- GPL repository at commit 48c5de0e1928d975bb69dfa7eef28b0b2d828425 (MIT): `cuasense/score.py` (index, matching rule, bootstrap over trajectories) and `cuasense/run.py` (n=8, temperature 1.0, top-p 0.9, per-context seeds). Read for method only; nothing is copied. Two deliberate differences here: unparsed samples never count as coinciding actions, and thresholds, controls, review flags and context digests are mandatory.
