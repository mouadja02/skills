---
name: skill-section-ablation-study
description: >-
  Use when you must decide which sections of ONE agent skill (SKILL.md) actually change an agent's behavior, or whether a skill can be shortened without loss, and pass rate alone cannot tell you. Derives one-section-removed, single-section, length-matched placebo and location-only variants from one canonical file, preflights every prescribed command in the sandbox, analyses repeated trials at the task level (first target edit, steps, stuck runs, dead-end calls) with exact paired tests, and emits keep/trim/rewrite decisions that refuse to rank an underpowered design. Re-run after a substantive skill edit or a model/harness change. Not for whole-skill on/off gating, trigger or routing tests, or iterative skill repair.
version: "1.0.0"
license: MIT
source: "https://arxiv.org/abs/2612.12725"
attribution: "Original workflow informed by Pasha et al., 'What Makes an Agent Skill Effective?' (arXiv 2612.12725, v1). The study's findings are one exploratory result (12 tasks per dataset, two Claude models, one harness, a post hoc trajectory metric) and are used only to motivate design rules. No paper or artifact code or prose is reused; the bundled helper and fixtures are independent and synthetic."
---

# Skill Section Ablation Study

A skill author tunes sections by feel and every section costs tokens on every read. This skill turns that into an experiment: take one canonical `SKILL.md`, derive variants that differ from it by exactly one section, run matched repeated trials, and read the trajectories, not only the pass rate. The output is a frozen campaign, a verified variant set, a run log, and a report that says per section whether to keep, trim, rewrite, or that the design cannot say.

## When to Use

- You are about to trim, split or rewrite a skill and want to know which sections carry the effect.
- A skill helps on one task set and not on another and you suspect a confound (location only stated in one section, commands that cannot run in the sandbox, ceiling tasks).
- A model or harness changed and a section's value may have moved.
- You maintain a catalog and need evidence for removing a section from a heavily used skill.

Do **not** activate for: deciding whether a skill helps at all or release-gating it (use `skillevaluator-operations`); iteratively repairing a failing skill (`skill-lifecycle-optimization`); static quality or smell review (`skill-smell-audit`); routing or trigger-rate tests; benchmark suite design (`harness-benchmarking`); trajectory failure analysis of one run set (`agent-trajectory-diagnostics`).

## Prerequisites

- Python 3 for `scripts/skill_ablation.py` (standard library only).
- A headless agent harness you control, a disposable sandbox, and a task set where each task has a hidden oracle and a known target file (the file the reference fix edits). The skill under study must name tasks it can plausibly help with.
- Per-run logs that give: pass/fail, steps, the step of the first edit to the target file (or null), stuck flag, dead-end call count, and optionally tokens, tools used and a failure class. [references/protocol.md](references/protocol.md) defines each field and how to extract it.

## Safety Boundaries

- This workflow never runs a campaign for you. A real campaign spends model budget, so run it only after the owner approves the budget, the task count and the harness; the helper itself makes no network or model calls and never executes the commands it finds in a skill.
- Run agents in a disposable sandbox with synthetic or public tasks and no production credentials. Treat the skill under study as untrusted text if you did not author it.
- Do not publish a section ranking from an underpowered design. The report's blockers exist to stop that.

## Procedure

1. **Freeze the question and the unit.** One skill, one model-harness pair, one task set. Write `campaign.json` from [the template](templates/campaign.json): conditions with kinds, tasks, `trials`, `step_budget`, `tool_allowlist`, primary metrics and equivalence margins. Commit it before any run. The unit of analysis is the task, not the run.
2. **Check the skill's structure.** The study needs at least two level-2 (`##`) sections with unique headings. A skill without labelled sections is refused rather than reported as a null result; restructure it first, as a separate change, and treat that as a different skill version.
3. **Audit location and information confounds.** If every task names its target file in only one section, removing that section also removes the location, and the "effect" of the section is mostly the location. Pass the exact location text:
   ```bash
   python3 scripts/skill_ablation.py variants --skill SKILL.md --out-dir ablation/variants \
     --single --placebo --location "src/parser.py" --fail-on-confound
   ```
   Exit 3 with `location_confounds` means: restate the location in every section (so each leave-one-out cost reflects method content only) or keep the `location_only` arm and read it as a separate condition. Use a per-task skill when tasks differ; one general skill rarely carries repository-scale tasks.
4. **Derive variants mechanically from the one canonical file.** The command above writes `full`, `minus_<section>`, optional `only_<section>`, optional length-matched `placebo_<section>` and `location_only`, plus `manifest.json` with section hashes. `no_skill` has no directory. Resources (`references/`, `scripts/`) must be identical in every arm; copy them in yourself. Then prove it:
   ```bash
   python3 scripts/skill_ablation.py verify-variants --skill SKILL.md --dir ablation/variants
   ```
   Re-run `verify-variants` immediately before the campaign; it fails when the canonical file changed after generation, when a variant was hand-edited, or when a removal differs from `full` in more than one section.
5. **Preflight the prescribed commands in the sandbox.** A section that tells the agent to run a command the sandbox cannot run produces dead-end calls and a spurious null (or a harmful section). Inside the sandbox image:
   ```bash
   python3 scripts/skill_ablation.py commands --skill SKILL.md --which --root /path/to/task/checkout
   ```
   Exit 3 lists unresolved executables, missing script arguments and unparseable lines. Fix the sandbox or the skill, then also execute each prescribed command once in the sandbox by hand; PATH resolution does not prove the command works.
6. **Screen for ceiling and floor.** Run `full` and `no_skill` once on all tasks. Drop or replace tasks every condition always solves, and tasks nothing solves. Isolated one-function tasks that every model solves cannot separate conditions. Tasks that already name the affected file leave no localisation headroom for the skill.
7. **Set the step budget above the latest first edit.** A budget is economical only if it exceeds the latest step at which runs still reach their first target edit. If it binds, delays are censored and the report warns.
8. **Run the campaign, serialized per task, six trials or more.** Same model, same harness, same allow-list, same hidden oracle, counterbalanced condition order. Log every run to JSONL. Three trials per condition moved a single condition by 16.7 points in the motivating study, so use at least six.
9. **Analyse.**
   ```bash
   python3 scripts/skill_ablation.py analyze --campaign campaign.json --runs runs.jsonl \
     --format md --out report.md --require-rankable
   ```
   Exit 3 means the design is incomplete (missing trials are listed) or not rankable; the report still prints the blockers and effect sizes when it can be built. Exit 2 means invalid logs.
10. **Decide per section from the report, not the headline.** Read [references/protocol.md](references/protocol.md) section "Decision rules". Keep a section only on evidence (Holm-adjusted exact p on a primary metric, with direction). Call a section a trim candidate only when its whole 95% interval sits inside the pre-declared margin. Overlap is common: any three of four sections may retain most of the gain, so a small leave-one-out cost can mean redundancy, not irrelevance; confirm a trim candidate with its `only_` and placebo arms before deleting text.
11. **Act in a separate change.** Edit the skill, regenerate variants from the new canonical file, and re-run only what the edit affects. Record the model, harness, version, task set and campaign hash next to the report; a result does not transfer across models or harnesses without a re-run.

## Reading the Report

- `blockers` mean no ranking is given: fewer tasks or trials than the campaign minimum, no informative primary metric, `environment_suspect` (the full skill makes dead-end calls at or above the alert level), or `underpowered_for_ranking` (the smallest attainable Holm-adjusted exact p exceeds alpha at the number of informative tasks).
- `warnings` do not block but must be quoted: `pass_rate_uninformative` (ceiling or floor; pass rate is dropped from equivalence), `step_budget_binding`, `allowlist_violations` (report them; do not call the tool set restricted).
- Decisions: `keep`, `trim_candidate`, `rewrite_or_remove_candidate` (removal helped), `mixed`, `inconclusive`, `not_rankable`.
- The power statement is generated from your data. A null at this size is "not resolved", not "no effect".

## Verification

- `python3 tests/test_skill_ablation.py` (offline, standard library) proves variant derivation, exactly-one-section differences, drift and tamper detection, fence-aware parsing, fail-closed structures, command extraction and resolution, the exact sign-flip test against an independent enumeration, task-level bootstrap, Holm adjustment, and every blocker.
- Before trusting a real report: `verify-variants` exits 0, `commands --which` exits 0 inside the sandbox, the run log passes `analyze` validation, and the report lists no blockers.

## Pitfalls

- Treating a pass-rate difference under about seven points as a section ranking at 12 tasks. The motivating study needed about 37 tasks to resolve a 6.9-point drop at 80% power; that number is theirs, so compute your own from the report.
- Choosing the headline metric after looking at the data. The study's own first-edit ranking was selected post hoc because only that metric varied; pre-declare primary metrics and confirm on a second task set or model before acting on a surprising result.
- Hand-editing a variant "just to tidy it". Every variant must come from the canonical file by the tool, or the one-section guarantee is lost.
- Counting never-edited runs as zero delay. The helper censors them at the step budget and reports the never-edited rate separately.
- Reading leave-one-out cost as the section's whole value. Sections overlap; use `only_` arms.
- Reporting a skill's benefit on tasks that state the fix as a benefit of skills that only give hints.
