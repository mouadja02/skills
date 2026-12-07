# Reporting and CI

## Evidence record

For every run preserve:

- SkillEvaluator version and package source/hash when available;
- target path, source repository, and exact revision;
- exact command and exit code;
- selected tiers/checks, thresholds, models, agents, attempts, and sandbox;
- report paths and checksums;
- start/end time and incomplete/skipped reasons;
- approval reference for downloads, provider calls, live runs, and external writes.

## Interpret JSON conservatively

From `skillevaluator-output-<timestamp>.json` or a Tier 1 report, read rather than infer:

| Field | Interpretation |
| --- | --- |
| `overall_passed`, `overall_status` | command gate result: passed, failed, or incomplete |
| `publication_status` | publication decision: pass, neutral, fail, or incomplete |
| `quality_summary[].overall_score`, `.grade` | quality score and grade |
| `severity_counts` | critical/high/medium/low finding totals |
| `finding_groups[]` | deduplicated findings with `finding_id` |
| `tier3.run_id` | live-run identity |
| bundle/member finding groups | keep bundle-owned findings separate from each member skill |
| Tier 2 catalog target/status | identify the compared catalog and whether each comparison completed |
| retained bundle preflight evidence | static Tier 1/Tier 2 evidence carried into a rebuilt Tier 3 report |
| interaction estimate and contributing cases | advisory paired bootstrap interval plus the number of cases that contributed |
| `<agent>/statistics.json` paired lift fields | advisory paired-case estimate, 95% bootstrap interval, and precision; absent when arm attempt counts are unequal |
| pass@k / pass^k | probability of at least one pass / probability every attempt passes; report both when `k > 1` |

`overall_passed: true` can coexist with advisory or skipped coverage. Claim publishable only when the required policy is satisfied and `publication_status` is `pass`.

## Replay saved bundle evidence

SkillEvaluator 1.4 retains passive static and runtime projections for bundle runs. Reviewed Python code can import:

- `load_plugin_runtime_report` to read a saved runtime snapshot;
- `render_plugin_runtime_reports` to render a report with retained static and runtime evidence;
- `render_plugin_static_reports` to render the saved static projection.

These helpers operate on saved evidence; they do not justify rescanning an untrusted source tree. Require the expected run ID, reject malformed or conflicting snapshots, and preserve an `INCOMPLETE` package-preparation state when rebuilding reports. A replayed report is a presentation of existing evidence, not a new evaluation.

## Final report template

```markdown
# Skill evaluation — <target@revision>

## Decision
- Status: PASS | FAIL | INCOMPLETE | ADVISORY ONLY
- Claim tested: <exact claim>
- SkillEvaluator: <version>

## Evidence
| Tier/check | Command | Exit | Report | Result |
| --- | --- | ---: | --- | --- |
| Quality | `...` | 0 | `...json` | 84.5/B |
| Harness | `...` | 0 | console/JSON | 6/6 load |
| Tier 3 | not run | — | — | unproven |

## Behavioral comparison
- Cases/attempts/agents: <counts>
- Baseline: <reported value or not run>
- With skill: <reported value or not run>
- Lift: <reported value or not established>
- Paired lift interval/precision: <reported values, inconclusive if interval crosses zero, or unavailable with reason>
- pass@k / pass^k: <reported values or not run>

## Findings
- <severity, finding ID, file, fix>

## Limitations
- <skipped tier, unavailable dependency, smoke-only scope, or model/harness not sampled>

## Reproduce
<exact pinned commands>
```

## CI progression

Start advisory, then gate only after a stable baseline:

1. Run Tier 1 reports without blocking.
2. Fix or explicitly waive reviewed findings.
3. Gate deterministic Tier 1 at a pinned CLI version and policy.
4. Add Tier 2 with a masked provider secret and pinned catalog.
5. Add Tier 3 as an advisory isolated job.
6. Make Tier 3 blocking only after variance, cost, and false-failure rates are understood.

Keyless Tier 1 pattern:

```bash
skillevaluator validate <skills-dir> --profile default --tiers 1 -c \
  -r json,markdown,sarif,junit -o reports --min-score 70
```

For the v1.4.0 reusable GitHub workflow, publish a complete Tier 1 SARIF scan only with an explicit stable configuration:

```yaml
permissions:
  security-events: write

with:
  scan-mode: all
  upload-sarif: true
  sarif-category: skillevaluator-tier1
```

Pin the reusable workflow in the caller's `uses:` line to a reviewed commit SHA rather than a mutable tag or branch. Use a stable `sarif-category` so reruns replace the same analysis instead of creating unrelated result streams. Changed-only scans and fork pull requests skip SARIF publication; do not report that skip as a successful Code Scanning upload. Code Scanning must be enabled, and the caller—not an untrusted fork workflow—must hold `security-events: write`.

CI must pin the package version, Python version, policy file, target paths, and report retention. Keep provider keys in CI secrets and never expose untrusted fork workflows to privileged secrets.

## Failure semantics

- Unknown command/flag: stop, record installed version, and consult `--help`; do not substitute a guessed command.
- Missing scanner: `INCOMPLETE`, not pass.
- Provider unavailable: model-backed tier `not run` or `incomplete`, not zero.
- Sandbox or agent startup failure: no measured Tier 3 run.
- Timeout: preserve partial artifacts, prove processes exited, and mark affected cases not run.
- Smoke run: readiness evidence only.
- Report parse failure: do not replace structured values with console impressions.
- CI workflow creation, PRs, comments, and report publication are external writes and retain their normal approval gates.
