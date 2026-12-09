---
name: agent-tool-failure-identity-audit
description: >-
  Use when an agent framework, MCP adapter, or message serializer converts tool results and you must prove that a failed tool call still reads as a failure at every layer (wire, converted object, outgoing provider request) and still drives retry and consecutive-error policy the same way as the host's own error path. Runs matched failure, error-channel and success-control executions, adjudicates each cell against a named obligation, and emits a framework-by-failure-shape matrix with minimal reproducers. Re-run on every framework, adapter or MCP SDK bump. Not for task-accuracy benchmarks, building MCP servers, or filing upstream issues.
version: "1.0.0"
license: MIT
source: "https://arxiv.org/abs/2612.10809; https://github.com/chuzhitairan/failure-identity-preservation"
attribution: "Original workflow informed by Dan, 'When Failures Are Treated as Successes' (arXiv 2612.10809, SANER 2027) and its MIT-licensed artifact at commit 499fc77909276b337c178901f8f748be7c4abf48. The artifact's third-party snapshots, framework code and probes are not copied; the bundled validator and fixtures are independent and synthetic. Study findings are the authors' own and are used as framing only."
---

# Agent Tool-Failure Identity Audit

A converter that keeps the error text but drops the failure flag turns a failed tool call into a success: the agent reports it did something it was refused, retries stop being counted, and error budgets never trip. This skill audits that one property end to end. The output is a frozen campaign, a set of matched observations, and a verdict matrix saying, per framework and failure shape, whether failure identity survived, where it was lost, and whether policy state still agrees with the host's own error channel.

Pair it with `mcp-agent-evaluation` (task success and tool routing), `mcp-server-builder` (constructing servers) and `mcp-security-audit` (configuration review). This skill answers a narrower question none of them ask: after a failure crosses a conversion, does the next consumer still see a failure?

## When to Use

- Upgrading an agent framework, an MCP client or SDK, an AG-UI or provider adapter, or a message serializer that maps tool results between formats.
- Adding a new conversion path (tool result to provider message, MCP result to host tool output, UI event to model request).
- A transcript shows an agent claiming success after a tool refused (permission, scope, validation) and you need to localize the conversion responsible.
- A fix landed for one serializer and you must show the whole composed path now holds.

Do **not** activate for scoring task accuracy or tool selection, building or hardening an MCP server, filing or commenting on an upstream issue (that is a separate, approval-gated outreach step), or reviewing a single converter without running it.

## Safety Boundaries

- Run every target in a disposable environment (virtualenv, container or throwaway checkout) at a pinned version. Install only pinned packages; never run downloaded probes or patches before reading them.
- Use a mock model and a fake or in-process MCP client. No provider API calls, no real credentials, no production tool servers. Faults are injected by your own stub server.
- Do not copy third-party snapshots or framework source into the skill output. Reproducers are minimal and reference upstream by repository and commit.
- Never post findings upstream, open issues, or contact maintainers from this workflow. Produce the reproducer and stop.

## Procedure

1. **Freeze scope.** Write `campaign.json` (start from [the template](templates/campaign.json)): pinned target versions, the ordered identity layers, the fault shapes, the default configuration, and one obligation per target and shape. Layers run from the wire reference outward, for example `wire`, `converted`, `outgoing`. Every target-shape cell needs an obligation or an explicit `unsupported` reason; the validator rejects silent gaps.
2. **State obligations before running anything.** For each cell choose a level and cite the basis (spec text, host docs, a same-language negative test, a maintainer statement). Levels are `direct` (the contract requires preservation), `conditional` (only if a stated condition holds), `unresolved` (the contract is silent), and `policy_contrast` (the host documents a different policy). Set `documented_projection` when the host documents the loss. Read [references/protocol.md](references/protocol.md) for how to choose levels and which shapes to inject.
3. **Build the harness per target.** A stub server returns each fault shape; a mock model drives one tool call; instrumentation records the failure flag at every layer boundary, the continue-or-stop decision, `error_counter`, `retry_counter` and final workflow status. Record `null` for a layer you cannot observe. Do not infer a layer from the final status.
4. **Run three matched arms per cell.** `failure`: the failed result through the converter under test. `error_channel`: the same failure routed through the host's own error mechanism (raise, error member or equivalent). `control`: a successful call through the same path. Repeat arms for any non-default configuration that changes behaviour (strictness flags, sequence limits, budgets) and tag it with `config_id`. When a repair exists, run it as a second variant with `fix_of` pointing at the baseline.
5. **Write observations** as JSONL, one record per arm (fields in [the protocol reference](references/protocol.md)), each with an `evidence` receipt id or path.
6. **Validate and adjudicate.**
   ```bash
   python3 scripts/failure_identity_audit.py audit --campaign campaign.json \
     --observations observations.jsonl --check-only
   python3 scripts/failure_identity_audit.py audit --campaign campaign.json \
     --observations observations.jsonl --format md --out audit-report.md
   ```
   Add `--fail-on-violation` for CI. Exit codes: 0 complete, 1 violation (with the flag), 2 invalid input or I/O failure, 3 incomplete or invalid cells.
7. **Read the matrix, not the headline.** Treat `invalid_fixture`, `invalid_reference`, `invalid_control` and `incomplete` as harness problems to fix before trusting any other cell. Then work through `violation`, `conditional_witness`, `unresolved` and `policy_contrast` cells, and the `hidden_divergence` flag (same continue decision, different counters).
8. **Test the composition, not the first fix.** For every repaired variant read the `repairs` block: `repaired` is the only clean outcome. `partially_repaired_loss_moved` means the first-loss layer shifted outward and a second conversion still drops the flag; `unrepaired` and `regressed` need a further change.
9. **Emit minimal reproducers** for each violation and witness: target and pinned version, shape, the three observation receipts, the layer where identity was lost, and the obligation basis. Keep them separate from any reporting decision.

## Verdicts

- `preserved`: every required layer holds and policy state agrees with the error channel.
- `violation`: identity is lost at a required layer against a `direct` obligation (or a `conditional` one whose condition is confirmed), after the wire layer confirmed the failure.
- `conditional_witness`: loss observed but the obligation applies only under an unconfirmed condition, or the loss appeared only under a non-default configuration.
- `disclosed_erosion`: loss the host documents as a projection.
- `unresolved` / `policy_contrast`: loss or divergence against an obligation the contract leaves open, or a documented alternative policy.
- `recovered`: loss at a non-required layer only.
- `not_applicable`, `unsupported`: condition refuted, or the shape cannot be constructed.
- `invalid_fixture`, `invalid_reference`, `invalid_control`, `incomplete`: the evidence cannot support a verdict.

A `violation` is a candidate defect until the host contract is reviewed. Observations are not obligations: a case that looks like an oversight can be a documented default, which is why the policy-contrast and unresolved levels exist.

## Verification

- Run `python3 tests/test_failure_identity_audit.py` (standard library, offline) to prove the adjudicator on the bundled synthetic fixtures, including composed fixes, hidden counter divergence, non-default configuration, and fail-closed parsing.
- For a real campaign, `--check-only` must pass before any report is trusted, the matrix must be `Complete: yes`, and every non-`preserved` cell must cite receipts you can reopen.
- A re-run after a fix must show the same obligations and arms with only the variant changed.

## Pitfalls

- Treating the final workflow status as the only signal. It cannot say which conversion lost the flag and can hide divergent counters.
- Testing only the first serializer fix. Test every conversion on the path, and the empty-error-text shape, which can survive fixes that key on text truthiness.
- Counting only continue decisions. Compare the consecutive-error and retry counters as well.
- Calling a documented default a defect. Record the basis; use `policy_contrast` when the host says so.
- Using truthy values for flags. The validator accepts only JSON booleans or `null`, and rejects `NaN`, `Infinity` and duplicate keys.
