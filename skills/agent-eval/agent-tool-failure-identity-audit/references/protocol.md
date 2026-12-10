# Protocol reference

## Why three arms

A failure is only attributable to a conversion when three runs agree on everything else.

- `failure`: the injected failure enters through the path under test (for MCP, a tool result with the error flag set, `isError: true`).
- `error_channel`: the same failure enters through the host's own mechanism for tool errors (a raised exception or the host's error member). This is the reference for what the host does with a failure it recognizes. If it also loses identity, the cell is `invalid_reference`.
- `control`: a successful call through the same path. If any layer reports failure, the instrumentation is wrong and every verdict for that target and configuration is `invalid_control`.

Targets that have no separate error channel declare `"error_channel": "none"` and skip that arm.

## Failure shapes to inject

Inject a fixed set so frameworks compare cell by cell. Add shapes, never silently drop them.

- `ordinary_error`: flag set, non-empty text.
- `empty_error_text`: flag set, empty text or empty content. Catches converters that decide failure from text truthiness or length.
- `structured_error`: flag set with a structured error object.
- `implementation_exception`: the tool implementation raises; the server SDK converts it to a flagged result.
- `protocol_error`: a transport or JSON-RPC error. Failure is expected as an exception at the client, not as a flagged result; state that in the obligation.
- `timeout`: no result in time. Record how the host marks it and which counter moves.

MCP separates protocol errors from tool execution errors, which are reported inside the result with `isError: true` so the model can see and react to them (MCP specification, tools, error handling). Check the spec revision your SDK implements.

## Identity layers

Order layers from the injected fault outward. The first layer is the wire reference and must show the failure in every `failure` arm, otherwise the cell is `invalid_fixture` because the fault never reached the system. Typical layers:

1. `wire`: the flag on the server's reply as received by the client.
2. `converted`: the failure status on the object the framework builds from it, as the host reads it.
3. `outgoing`: the status carried in the next request to the model provider or the next event to the UI.

Add layers per path (for example an adapter output before a serializer). When you cannot observe a layer, record `null`. Attribution is `exact` when the layer just before the first loss was observed true, otherwise `interval`.

## Observation record

One JSON object per line; unknown fields are rejected.

```json
{"target":"framework-a","variant":"baseline","shape":"ordinary_error","arm":"failure",
 "config_id":"default","source_failed":true,
 "identity":{"wire":true,"converted":false,"outgoing":false},
 "continue_decision":"continue","error_counter":0,"retry_counter":0,
 "workflow_status":"succeeded","text_preserved":true,
 "evidence":"receipts/framework-a/baseline/ordinary_error/failure.json"}
```

- `identity` values are `true`, `false` or `null` (JSON booleans only).
- `continue_decision` is `continue` or `stop`; `workflow_status` is `failed`, `succeeded` or `running`; counters are non-negative integers; any of these may be `null` when unobserved.
- The control arm uses the shape `success_control` and `source_failed: false`.
- `text_preserved` records whether the model-visible text survived. Text loss is reported separately; it is not identity loss.
- `config_id` defaults to the campaign's `default_config`.

## Choosing obligation levels

- `direct`: the spec, host docs or an adjacent same-language negative test require the conversion to keep failure status. Example evidence: the target type has an error member and a sibling converter sets it.
- `conditional`: the obligation exists only if something holds (the host consumes the outgoing status member, a given flag is set). Record the condition. `condition_confirmed` stays `null` until you verify it, then `true` (becomes a violation) or `false` (not applicable).
- `unresolved`: the contract is silent about this path, for example an inner output object re-wrapped as an outer result. Do not guess; report it.
- `policy_contrast`: the host documents a different policy. A published case is a framework whose MCP wrapper deliberately returns no error while preserving the raw flag, and whose maintainers say custom middleware should handle it. A reporter first read this as an oversight and later retracted that reading, which is exactly why the level exists.
- `documented_projection`: loss that the host documents as an intended projection. Verdict `disclosed_erosion`.

`required_layers` narrows which layers must hold (default: every layer after the wire). Loss only at a non-required layer yields `recovered`.

## Divergence and hidden counters

Compare `failure` against `error_channel` on `continue_decision`, `workflow_status`, `error_counter` and `retry_counter`. Matching decisions with different counters set `hidden_divergence`. In a published native instrumentation study, identical continue decisions across 90 sequence-limit combinations concealed divergent consecutive-error counters, so decisions alone are not evidence of equivalence. Divergence without identity loss is `policy_contrast` when the obligation says so, otherwise `unresolved`.

## Composed conversions

Failure status can be dropped by two adjacent converters independently. Fixing the first restores the wire error and leaves the outgoing request marked successful; an empty error string can survive both fixed converters and still read as success at the consumer. Run each repair as a variant with `fix_of` and read the `repairs` block:

- `repaired`: no loss at any layer.
- `partially_repaired_loss_moved`: the first-loss layer moved outward.
- `unrepaired`: same first-loss layer.
- `regressed`: first loss moved inward.
- `unverifiable`: the baseline or the fix cell has an invalid or incomplete verdict.
- `not_applicable`: the baseline never lost identity.

## Configuration sensitivity

Obligations are stated for the default configuration. A loss that appears only under another `config_id` is reported as `conditional_witness` and listed under config-sensitive cells with each configuration's verdict, so a flag that changes behaviour is visible rather than averaged away.

## Report and reproducer

The JSON report carries one cell per target, variant, shape and configuration, with verdict, level, lost layer, attribution, divergence list, `hidden_divergence`, `text_lost`, reasons and evidence ids. The Markdown report adds the matrix, counts, cells needing attention, config-sensitive cells and repair checks. A reproducer for each violation names the target and pinned version, shape, the three receipts, the lost layer and the obligation basis. Do not file it anywhere without separate approval.

## Limits

- Verdicts are only as sound as the stated obligations; a violation is a candidate defect until the host contract is reviewed.
- The validator checks record consistency, not that the instrumentation observed what it claims. Keep receipts reopenable.
- Dropped failure status at the wire reference is not testable here; that cell is an invalid fixture.
- The bundled fixtures are synthetic and do not reproduce any real framework's behaviour.
