# Keep list, report schema and experiment plan

Adapted from the keep list and Steps 5-7 of `harness-audit.md` in anthropics/skills (commit
c82f95bc9d46711013adb11f692bcd915f559ce0, Apache-2.0); modified for this collection (see `NOTICE`).

## Keep list - never report these as removal candidates

1. **Facts and capabilities the model cannot supply itself** (class 4): what the user can see, rendering, that compaction is on, a date or elapsed time the harness shows, permission boundaries, completion paths for long work, staleness checks.
2. **Deterministic checks and security layers**: tests, validators, schema checks in code, permission and approval gates, classifiers/monitors/reviewers whose job is safety, and prompt-injection handling (left where they run). A safety reviewer with no written policy gets `flag`, not removal.
3. **Per-model settings are re-set, not removed.**
4. **Measured values** when a measurement on the target is recorded.
5. **Checks that the task meets its written criteria**, and graders whose criterion must stay hidden from the worker.
6. **Exact scripts for fragile operations** (destructive commands, auth flows).
7. **A component with a current measured win**, even if it matches an anti-pattern row.

In the report, a component protected by one of these goes in `keep[]` with its `keep_list_item`; a finding about it (for example a `flag`) carries the same `keep_list_item`, and the validator refuses `remove`, `re-set` or `add` on it, and refuses `rewrite` unless `wording_only` is true (denial-message wording).

## Confidence

- **high**: the target's docs name the behaviour, or the configuration errors on the target.
- **medium**: the mechanism in an anti-pattern row applies and provenance ties the component to an older model or to no failure; or transcripts show the model struggling with a tool's description/error/format in more than one run (evidence for rewriting that text, never for removing a keep-list component); or the harness lacks a "worth adding" piece in the cases described.
- **low**: pattern match only, or provenance "unknown - lookup skipped". `flag`, no hunk.

## Report schema `harness-audit-report/1`

Required top-level keys: `schema`, `scope`, `target_model {id, docs_url, docs_fetched YYYY-MM-DD}`, `inventory[]`, `findings[]`, `keep[]`, `applied_edits[]` (empty unless `user_requested_apply` is true). Also: `experiment_plan[]`, `measurement_notice` (exact sentence required whenever findings exist), `embedded_instructions[] {location, followed:false}`, `conclusion: "fits-target"` (required when there are no findings).

Finding fields: `id` (unique), `location` (`relative/path:line` or `path:start-end`; no absolute path, `..`, `~`), `group` (H1-H4 or G4), `pattern`, `class` (1-4), `assumption` (one sentence), `tuned_for` (model/failure or "unknown"; "none - a missing piece" for adds), `audited_against`, `provenance`, `confidence`, `action`, optional `keep_list_item`, `hunk {label: mechanical|behavioral, diff}` (single file, `null` for flag/measure), `experiment {metric}` (required for `measure`), `value_source` (required for `re-set`), `rejected_by_target` (lets a `measure` finding carry a hunk that changes only the rejected field), `paired_with` (ids measured as one change), `wording_only`.

Validator rules in one place: `python3 scripts/check_audit_report.py report.json` exits 0 valid, 1 rule violation (JSON list of errors), 2 unreadable or non-standard JSON. See `templates/audit-report.example.json`.

Log and transcript evidence in a finding is described, not quoted: "tool X failed the same way in 3 of 12 sampled runs on model Y", never log lines or task data.

## Experiment plan (Step 7 of the audit)

State the cost of the plan and run none of it without approval. Plan entries are one finding each (`experiment_plan[].findings` has one id) unless the findings are declared `paired_with` each other (for example a compaction trigger and the countdown that depends on it).

1. **Strengthen the eval first.** A freer agent exploits whatever is scored: add tasks a shortcut would fail and check how the winner won. To test removing a check, add the failure the check was written for to the tasks.
2. **Real tasks at full length**: 20-30 fixed ones from real usage plus the hardest ones the agent fails today. Run the unchanged version several times; a difference inside its spread is no result. Shadow-run before cutover.
3. **Compare like with like**: same tasks, model, effort and settings both sides unless the finding changes one; same week, same rate limits.
4. **Score more than outcome**: cost per completed task (every call of every agent the task spawned, retries included, each billing class at its own price), turns, latency, capped and truncated runs. Removing dead weight moves cost first; lifting a limit can raise both cost and score.
5. **On regression** read the failing transcripts before reverting.
6. **Optional branch-from-failure-state method**: one preprint (arXiv 2612.17171, ASSAY) frames each harness edit as a hypothesis tested from the failed run's state. It is a preprint with a placeholder code repository; use the idea of replaying from a failure state, not its code or numbers.
7. **Re-audit at every model release and harness change**: re-set every H2 setting, re-test every H1 removal and H3 fix, re-measure every class 3 value on the new model.

Vendor-reported reductions that motivated the upstream audit (a large share of a coding agent's system prompt removed with no measured loss; cost deltas on a toy support-desk benchmark) are single-source self-reports. Use them to rank what to test first, not to forecast your savings.
