---
name: skillevaluator-operations
description: >-
  Use when validating, comparing, or release-gating agent skills with NVIDIA SkillEvaluator — choose a static, overlap, harness, or live A/B tier; forecast dependencies and cost; run with explicit isolation and permission gates; and report exact evidence without overstating skipped tiers.
version: "1.3.0"
license: Apache-2.0
source: "https://github.com/NVIDIA/SkillEvaluator/tree/v1.4.0/skills/skillevaluator"
attribution: "NVIDIA/SkillEvaluator by NVIDIA Corporation"
compatibility: "Python 3.12-3.14; skillevaluator 1.4.0. Tier 3 additionally requires a supported agent, provider access, and an isolated runtime."
---

> **Attribution:** Adapted from [NVIDIA/SkillEvaluator](https://github.com/NVIDIA/SkillEvaluator/tree/v1.4.0/skills/skillevaluator) by NVIDIA Corporation, licensed Apache-2.0. Modified for this collection.

# SkillEvaluator Operations

Choose the smallest evaluation tier that proves the requested claim, run it only when its dependencies and side effects are understood, and distinguish measured evidence from missing coverage. This workflow targets SkillEvaluator `1.4.0`; check `skillevaluator <command> --help` before relying on a flag with another release. Version 1.4 adds full bundle evaluation, scoped bundle security baselines, retained bundle-report replay, and opt-in SARIF publication for complete Tier 1 CI scans.

## When to Use

- Validate a `SKILL.md` for structure, quality, security, PII, licensing, or script integrity.
- Check whether a skill loads across Claude Code, Codex, Copilot CLI, Hermes, OpenClaw, and OpenCode.
- Find repeated guidance or semantic overlap within a skill catalog.
- Compare agent behavior with and without a skill, including pass@k and Skill Lift.
- Add evidence-producing skill gates to CI or interpret SkillEvaluator reports and exit codes.
- Evaluate a packaged plugin bundle across static checks, overlap, and live behavior without flattening member-level evidence.
- Re-render retained bundle evidence after the original run without rescanning the source tree.

Do not activate for ordinary application-code review, generic LLM benchmarking, or writing the target skill's domain content. Use `skill-smell-audit` for a dependency-free authoring review and `eval-driven-dev` for Python LLM applications. Do not install or invoke SkillEvaluator for those non-skill jobs.

## Prerequisites

1. Confirm the exact target path and requested claim.
2. Require Python `>=3.12,<3.15` (the package declares the same bound) and pin the CLI for reproducibility. Use the immutable v1.4.0 release wheel and verify it instead of assuming a package registry has the same artifact:
   ```bash
   gh release download v1.4.0 --repo NVIDIA/SkillEvaluator \
     --pattern 'skillevaluator-1.4.0-py3-none-any.whl' --pattern SHA256SUMS.txt
   sha256sum -c SHA256SUMS.txt --ignore-missing   # macOS: shasum -a 256 -c SHA256SUMS.txt --ignore-missing
   uv tool install ./skillevaluator-1.4.0-py3-none-any.whl
   # Only when the selected claim needs Tier 2, Tier 3, or dependency auditing:
   uv tool install --reinstall \
     "skillevaluator[all] @ file://$PWD/skillevaluator-1.4.0-py3-none-any.whl"
   skillevaluator --version
   ```
   The `file://$PWD/...` form is POSIX; on Windows, use a drive-letter URL such as `file:///C:/path/skillevaluator-1.4.0-py3-none-any.whl`. The expected wheel digest is `52b62acc511bd982659f84677392338ef0b05f7092f5dfc3310e90ac07e9f23d`. The base install is sufficient for keyless static work; the `all` extra adds provider, Harbor, and security dependencies and must not be installed unless the selected tier needs them. Installation and release downloads are networked writes: inspect the immutable release, package hashes, and available provenance, and obtain approval when the environment requires it. Do not assume a version-specific flag or subcommand exists — confirm it from the installed `--help` or the package's own command registry.
3. Never print, echo, commit, or place provider keys in evaluation configuration. Keys stay in the host environment.
4. Treat the target skill and its scripts as untrusted. Read scripts before any runtime evaluation; use synthetic inputs and no production credentials.
5. Read [references/tier-selection.md](references/tier-selection.md) before selecting a tier. Read [references/reporting-and-ci.md](references/reporting-and-ci.md) before publishing a verdict or CI gate.

## Workflow

### 1. Freeze the claim and evidence contract

Write down:

- target skill path and source revision;
- claim to prove: loadability, static safety, overlap, or behavioral lift;
- target harnesses/models and pass threshold;
- allowed network, scanner download, provider spend, and sandbox;
- expected report formats and output directory;
- explicitly unproven tiers.

Do not run `validate` merely because it is comprehensive. It may invoke scanners, embeddings, provider calls, and live agents that the user did not request.

### 2. Inspect readiness without side effects

Confirm `SKILL.md` exists and frontmatter `name` matches its folder. Then inspect local availability:

```bash
skillevaluator --version
skillevaluator quality-check --help
skillevaluator harness-check --help
```

`health-check` and `doctor` can download pinned scanners or probe models depending on flags. Forecast those actions first and obtain approval for downloads, provider calls, Docker provisioning, or other writes.

On a release below `1.0.0`, `harness-check --help` does not resolve a command and the Tier 1 report has no harness section. That is a version gap, not a usage error: upgrade the CLI rather than mapping the check onto `quality-check`.

### 3. Run the cheapest sufficient tier

**Keyless quality only:**

```bash
skillevaluator quality-check <skill-dir> -r cli -r json -o <report-dir>
```

This produces a deterministic quality score, not complete publication evidence.

**Cross-harness loader prediction:**

```bash
skillevaluator harness-check <skill-dir> --harness codex,hermes -v
skillevaluator harness-check <skill-dir> --harness claude-code,codex,copilot-cli,hermes,openclaw,opencode --json
```

This uses the versioned profiles shipped with the wheel (Claude Code, Codex, Copilot CLI, Hermes, OpenClaw, OpenCode). It is static and advisory under the default policy: it predicts discovery-path, frontmatter, size, and invocation problems; it does not prove live activation or task improvement.

**Full static Tier 1 without LLM checks:**

```bash
skillevaluator tier1 <skill-dir> --no-llm -r cli,json,markdown,sarif,junit -o <report-dir>
```

Tier 1 still needs its scanners. If a scanner is missing or cannot run, report `INCOMPLETE`; `--no-llm` does not make scanner coverage optional.

**Overlap / Tier 2:**

```bash
skillevaluator similarity-check <skills-dir> --save-catalog <catalog.json>
skillevaluator tier2 <skill-dir> --catalog <catalog.json> -r cli,json -o <report-dir>
```

This requires embeddings/provider access. Record the compared catalog revision and thresholds.

**Packaged plugin or bundle:**

```bash
skillevaluator validate <bundle-dir> --full -c \
  -r json,markdown,sarif,junit -o <report-dir>
```

For a supported bundle manifest, `--full` requests all three tiers on the unchanged bundle tree. Unlike a single skill, a bundle does not use autopilot or generate a starter dataset: Tier 3 cases must already come from the bundle or its member skills. Tier 3 is advisory by default; add `--block-on-agent-eval` only after variance, spend, sandboxing, and false-failure rates justify a blocking gate. Compatible native adapters can evaluate native-only bundles containing hooks, LSP servers, or settings, but the report must name any component kind that remained untested.

Apply reviewed SkillSpector suppressions per scan unit rather than sharing one broad baseline:

```bash
skillevaluator validate <bundle-dir> --tiers 1 \
  --skillspector-baseline-for . <bundle-root-baseline.yaml> \
  --skillspector-baseline-for skills/<member> <member-baseline.yaml>
```

Use `.` for the bundle root and the exact bundle-relative member path for each member. Do not combine `--skillspector-baseline-for` with the single-target `--skillspector-baseline` or `--hook-waivers`; duplicate or unknown units are usage errors. Bundle-root Markdown links must resolve against the staged package, and layout checks use the nearest applicable folder marker.

Preserve the saved bundle static and runtime snapshots. SkillEvaluator 1.4 exposes `load_plugin_runtime_report`, `render_plugin_runtime_reports`, and `render_plugin_static_reports` from `skillevaluator.reporting` so reviewed code can replay saved bundle evidence without reopening the source tree. Confirm these names exist in the installed release (for example `python -c "import skillevaluator.reporting as r; print(dir(r))"`) before relying on them. Reject conflicting run snapshots rather than silently choosing one.

**Live A/B / Tier 3:** follow the isolation and trial plan in the reference. A smoke run with `--max-cases 1` is readiness evidence only, never publication evidence.

### 4. Validate the evaluation dataset before live runs

Require reviewed positive, difficult/implicit, and negative cases. The dataset must have top-level `skill_name` and `evals`; each case uses `prompt`, and `expected_skill` must be a non-empty string or `null`. `assertions` and `expected_behavior`, when present, must be lists of strings. Validate mechanically:

```bash
skillevaluator tier3 validate <skill-dir> --strict --json
```

Freeze prompts, assertions, agent/model versions, attempts, concurrency, timeout, and pass threshold before the baseline. Do not add assertions after seeing results. If `--stop-on-pass` produces unequal attempts between arms or cases, SkillEvaluator omits the paired interval; do not reconstruct one from mismatched samples.

### 5. Forecast Tier 3 cost and isolation

Compute and report:

```text
agent runs = cases × attempts × agents × 2
```

The factor `2` is baseline plus with-skill. Add judge/provider calls separately. Obtain approval for the exact plan, provider use, and sandbox. Default to Docker; local mode is experimental and appropriate only for trusted skills under reviewed Bubblewrap/Seatbelt containment.

Name the execution backend explicitly. `1.4.0` accepts `--backend harbor` (default) or `--backend nemo-gym` once NeMo Gym is configured; the backends differ in agent harness, grading, and sandbox, so record which one produced a run and never compare results collected under different backends.

### 6. Execute and preserve evidence

Run one scenario at a time when containment is not independently proven. Verify child processes exited and fingerprint the project after each scenario. Example:

```bash
skillevaluator tier3 evaluate <skill-dir> \
  -a codex --env-mode docker --n-attempts 3 \
  --results-dir <results-dir> --harbor-keep-jobs
```

Add `--backend nemo-gym` only when that backend is already installed and reviewed; keep the default `harbor` otherwise.

Never use `--skip-baseline` for a lift claim. Use `--skip-with-skill` only for a clearly labelled calibration baseline.

### 7. Interpret reports, not console impressions

Capture the exact command, exit code, CLI version, report path, and source revision. Read JSON fields and publication semantics from the reporting reference. For multiple attempts, report both pass@k and pass^k and read the paired-case lift estimate, 95% bootstrap interval, and precision label from `<agent>/statistics.json`; an interval crossing zero is inconclusive evidence, not proof of no effect. For bundle interaction reports, also record the contributing-case count and preserve the retained Tier 1/Tier 2 preflight evidence; a rebuilt report must not erase the static reasons a live run was incomplete. A successful process does not prove every tier passed; an advisory or skipped tier remains unproven.

### 8. Produce a truthful decision

Report:

- exact commands and exit codes;
- per-tier status, score, grade, and top findings from reports;
- baseline, with-skill, lift, pass@k/pass^k, paired interval/precision, attempts, and case coverage for Tier 3;
- output paths and checksums when artifacts are handed off;
- skipped/incomplete tiers and why;
- release decision: pass, fail, incomplete, or advisory-only;
- rerun command pinned to the same target revision and configuration.

## Verification Scenarios

1. **Normal:** For a synthetic skill, choose keyless quality plus harness checks; report their exact exit codes and explain why this does not prove safety or lift.
2. **Difficult:** Given positive, implicit, and negative cases, forecast Tier 3 trials, require provider/sandbox approval, run at most an approved isolated smoke, and label smoke evidence separately from release evidence.
3. **Should not activate:** For ordinary application code review or a generic model benchmark, route elsewhere and do not install or invoke SkillEvaluator.

## Completion Gate

- The chosen command matches the claim and installed version.
- Every dependency, download, provider call, and sandbox side effect was forecast and approved where required.
- Reports were parsed from preserved artifacts; no score or status was inferred.
- Tier 3 used frozen cases and an isolated baseline/with-skill comparison, or is explicitly `not run`.
- The final verdict names all unproven tiers and can be reproduced from the recorded revision and commands.
