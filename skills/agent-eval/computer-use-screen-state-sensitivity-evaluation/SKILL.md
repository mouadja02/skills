---
name: computer-use-screen-state-sensitivity-evaluation
description: >-
  Use when you must test whether a browser or desktop (computer-use / GUI) agent actually conditions its next action on the current screenshot, or just replays what the instruction and action history make plausible. Builds matched original/edited-screen pairs with identical instruction and history, samples repeated actions per context, scores a chance-corrected Screen Sensitivity Index with trajectory-level bootstrap intervals and null/cosmetic controls, and reports it beside task success with parse failures and the least-sensitive inputs. Not for running a browser task, building a GUI benchmark, or scoring step accuracy.
version: "1.0.0"
license: MIT
source: "https://arxiv.org/abs/2612.04357; https://github.com/yanghyeonseo/GPL; https://huggingface.co/datasets/yanghs1018/CUASense"
attribution: "Original workflow informed by Yang, Jeon, Baek and Shin, 'Grounded Policy Learning for Computer Use Agents' (arXiv 2612.04357) and its MIT-licensed CUASense protocol (GPL repository commit 48c5de0e1928d975bb69dfa7eef28b0b2d828425; dataset card MIT, derived from MIT-licensed AgentNetBench/OpenCUA). The Screen Sensitivity Index definition is theirs. The bundled scorer, ledgers, controls, validation rules and fixtures are independent and synthetic; no upstream code, screenshots or data are copied."
---

# Computer-Use Screen-State Sensitivity Evaluation

Imitation data makes most recorded actions succeed, so a computer-use agent can predict the next action from the instruction and its previous actions without reading the screen. Task success cannot tell the two apart. This skill measures the missing property: when only the current screenshot changes, does the action distribution change? The output is a frozen campaign, a validated ledger of every sampled action, and a report with a chance-corrected sensitivity score, intervals, control results and the inputs where the agent ignored the screen.

Pair it with a task-success harness (`harness-benchmarking`, `agentic-eval`) rather than replacing it: sensitivity says whether the screen is used, success says whether the result is right.

## When to Use

- Choosing, fine-tuning or regression-testing a GUI agent and you need evidence it is grounded in the screen, not in history or instruction priors.
- A benchmark score looks high but trajectories are short, repetitive or scripted and you suspect replay would also pass.
- You changed the prompt, screenshot scaling, history window, parser or model and need a before/after on screen dependence.
- A transcript shows plausible actions that do not match what was on screen.

Do **not** activate for operating a browser or desktop to finish a task (`browser-use`, `chrome-devtools`, `peekaboo`), verifying a GUI tool in a VM (`vm-lab`), scoring end-to-end task success or step accuracy, or building a new GUI benchmark or reward model.

## Safety Boundaries

- The whole campaign is offline: recorded trajectories, stored images and model calls through a reviewed adapter. No live GUI actions, no logins, no purchases. The bundled scorer calls no model and no network.
- Model calls need an explicitly authorized endpoint, key and spend cap. Never put keys, cookies or private screenshots in a ledger; ledgers hold SHA-256 digests, not images.
- Trajectories and screenshots can contain personal data. Use recorded or synthetic sessions you may process, and keep images outside the repository.
- Do not run downloaded benchmark code or agent adapters before reading them. A third-party dataset keeps its own license and terms.

## Procedure

1. **Freeze the campaign** before sampling. Copy [templates/campaign.json](templates/campaign.json) and set: policy id and exact version or digest, sampling (`n`, temperature, top-p), equivalence rules, bootstrap seed and draws, strata fields, minimum trajectories per stratum, and **all thresholds** (`min_ssi`, `max_control_ssi`, `max_unparsed_rate`, optional `min_task_success`). The template values are placeholders to justify, not defaults; the scorer refuses a campaign without thresholds. Read [references/protocol.md](references/protocol.md) first for how to choose them.
2. **Build matched pairs** from recorded trajectories with ground-truth history. Each pair keeps the instruction and history identical and changes only the current screenshot. Create three kinds:
   - `state_change`: a reviewed edit after which the correct next action should change (previous screen, an element replaced by another state, or removed).
   - `null_control`: the identical screenshot. Its SSI must be about 0; it measures sampling noise and catches context leaks.
   - `cosmetic_control`: a pixel change reviewers judge irrelevant to the action. A high SSI here means the agent reacts to noise.

   Record for each pair the three digests per arm (`instruction_sha256`, `history_sha256`, `screenshot_sha256`), the trajectory id, step, strata labels, an optional normalized `target_box`, and for edits the `edit_review` (boolean `state_changing`, reviewer, rationale). Keep a second reviewer for `state_change` edits; an unreviewed edit is a guess about what should change.
3. **Sample.** For every pair and both arms draw exactly `n` actions with the frozen settings, from the same prompt template, history window and image scaling. Never reuse a context across arms, never let the agent see its own earlier samples.
4. **Write the ledgers** (formats in [the protocol reference](references/protocol.md)): `pairs.jsonl`, `responses.jsonl` (one row per sample, with the digests of the context actually sent and `status` `ok` or `unparsed`), and `run.json` (what was actually run). Canonicalize each parsed action to the allowed types; mark anything you cannot parse `unparsed` rather than guessing.
5. **Score and gate.**
   ```bash
   python3 scripts/screen_sensitivity.py score --campaign campaign.json --pairs pairs.jsonl \
     --responses responses.jsonl --run-config run.json --check-only
   python3 scripts/screen_sensitivity.py score --campaign campaign.json --pairs pairs.jsonl \
     --responses responses.jsonl --run-config run.json --task-success task_success.json \
     --format md --out sensitivity-report.md
   ```
   Add `--fail-on-verdict` for CI. Exit codes: 0 scored, 1 overall verdict `insensitive` (with the flag), 2 invalid input or I/O failure, 3 evidence incomplete, confounded, deviating from the frozen protocol, or controls missing or untrusted.
6. **Fix the evidence before reading the number.** A non-empty `blockers` list means do not report sensitivity: invalid pairs (confounded history, edit not reviewed, screens identical), missing samples, context digest mismatches, protocol deviations, unparsed rate above threshold, no `null_control`, or a failed control. Repair the data or the adapter and rerun; never relax a threshold after seeing the score.
7. **Read the report on two axes.** Sensitivity verdicts are `sensitive` (interval lower bound at or above `min_ssi`), `insensitive` (upper bound below it) or `inconclusive`. Strata with fewer than the minimum trajectories are always `inconclusive`. Task success is supplied separately and is classified jointly only when the run is trusted and the sensitivity verdict is decisive.
8. **Inspect the least sensitive inputs.** For each, compare the modal original and swapped actions and open the real screenshots. Decide whether the edit truly should change the action (fix the pair), the agent ignores the screen (finding), or the prompt hides the current frame from the model (adapter bug).
9. **Report** the campaign id and digests, SSI with interval by scope, controls, parse-failure rate, task success as its own line, the joint reading, and the examples. State that sensitivity is not correctness.

## Reading the result

- `sensitive` + high success: screen-conditioned and succeeding. `sensitive` + low success: the agent reads the screen but plans or grounds wrongly; debug errors, not replay.
- `insensitive` + high success: the benchmark may be solvable without the screen; do not credit success to grounding. `insensitive` + low success: neither.
- Null-control SSI well above its threshold means sampling noise, a nondeterministic image path or a context leak; the sensitivity results are untrusted.
- Cosmetic-control SSI above its threshold means the agent is brittle to irrelevant pixels, even if state-change SSI looks good.
- SSI 0 means the two screens give the same action distribution, however random the agent; SSI 1 means the actions never coincide. A purely random agent scores about 0, so high randomness cannot masquerade as sensitivity.

## Verification

- Run `PYTHONDONTWRITEBYTECODE=1 python3 tests/test_screen_sensitivity.py` (standard library, offline). It covers equivalence boundaries (pointer tolerance, text similarity, key and scroll canonicalization), known SSI values, trajectory-level bootstrap determinism, sensitive, replay, partial and over-sensitive policies, unparsed handling, confounded, unreviewed and incomplete pairs, protocol deviation, missing controls, and fail-closed parsing (NaN, duplicate keys, huge numbers, bad shapes, unwritable output).
- Score the bundled example: `python3 scripts/screen_sensitivity.py score --campaign tests/fixtures/example/campaign.json --pairs tests/fixtures/example/pairs.jsonl --responses tests/fixtures/example/responses.jsonl --run-config tests/fixtures/example/run.json --task-success tests/fixtures/example/task_success.json --format md`. The synthetic policy ignores the screen on every third trajectory, so SSI lands near 0.7 with a wide interval and an `inconclusive` verdict.
- For a real campaign, the report must show `Trusted: yes`, a scored null control within threshold, and every non-`sensitive` scope explained.

## Pitfalls

- Letting unparsed outputs match each other: identical garbage looks like consistent behavior. The scorer excludes them and gates their rate.
- Reporting a raw "action unchanged" rate. It is not chance-corrected: a high-entropy agent looks sensitive and a stable one looks insensitive for the wrong reason.
- Averaging per-input indices: inputs with little within-screen agreement then dominate. The scorer pools the sums and flags inputs where every sample differs (`undefined_inputs`).
- Resampling inputs instead of trajectories for the interval; steps of one trajectory are correlated and the interval comes out too narrow.
- Using the agent's own history instead of ground-truth history, so the two arms diverge before the screenshot matters.
- Treating an edit as state-changing without review; the metric then penalizes a correct agent.
- Comparing scores across runs with different `n`, temperature, image scaling, history window or equivalence rules. Deviations are reported, not averaged.
- Reading high sensitivity as correctness. It only says the screen mattered.
