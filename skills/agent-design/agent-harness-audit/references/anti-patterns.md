# Anti-pattern groups for a harness audit

Adapted (shortened and reworded, provider-neutral) from Group H1-H4 of `harness-audit.md` in
anthropics/skills at commit c82f95bc9d46711013adb11f692bcd915f559ce0 (Apache-2.0). Modified for
this collection; see `NOTICE`. Signals are greppable starting points: `scripts/harness_signals.py`
emits them with the ids shown in brackets. Each row: **Assumption** (the old limitation),
**Why it may be stale**, **Fix** (the report action), **Keep when**. Per-model facts such as
defaults, minimums and which direction behaviour moved come from the target's current docs, recorded
with a fetch date; if the docs are silent, the action is `measure`, never an inferred direction.

## Group H1 - Guards the target model may no longer need (class 1)

- **Read-before-edit gate on file tools, or descriptions saying a call "will fail" without a prior read** [`H1-read-before-edit`]
  - Assumption: the model edits blind. Stale because: the model judges the precondition; the gate forces precautionary reads, each an extra request.
  - Fix: `remove` where the eval holds, and make the tool description say truthfully when a guard fires.
  - Keep when: it is a **staleness check** (the file changed since it was read). That is class 4.
- **Required todo/plan/think tool, "use the task list" reminders, injected checklists** [`H1-plan-tool`]
  - Assumption: the model loses the plan. Stale because: current models plan in their own output; a required tool adds a call per step and its list goes stale.
  - Fix: let the model plan in text; for open-ended work state the goal and what done looks like. Keep a task list only where a UI shows it.
- **Context resets, session rotation, fixed sprint loops with re-planning at each boundary** [`H1-context-reset`]
  - Assumption: the model degrades as context fills. Stale because: each reset throws away working state.
  - Fix: one continuous session with the provider's compaction or context management; keep the spec/plan step. `measure` before switching where the provider's default costs more per token.
- **Fixed sequence of model calls for open-ended work (chain of single calls, one prompt per output part joined in code, classifier choosing one fixed path)** [`H1-fixed-pipeline`]
  - Assumption: the model cannot choose its next step. Fix: `rewrite` as one loop given the goal, tools, definition of done and a way to check; replace one step per hunk.
  - Keep when: inputs fully determine outputs (deterministic code), a named constraint exists (context size, wall-clock, permission boundary), a person must decide, or the process must be predictable (audited/regulated). A safety classifier or a cost-routing classifier is not this pattern.
- **Reviewer, advisor or specialist at or below the lead's tier on every step, added for accuracy on work that fits one context** [`H1-review-stage`]
  - Fix: one loop, one model; where a quality check is required run it once on the finished result (deterministic check, or the existing reviewer as a grader).
  - Keep when: it checks the task against **written criteria**, or it is a safety/permission reviewer with a **written policy**. A "safety" reviewer whose prompt names no policy gets `flag` (owner writes the policy or confirms it can go), not removal. A reviewer that also judges quality: keep only the written-policy safety part and apply this row to the rest.
- **Specialist sub-agents split by team/product/segment with a router; specialists run in sequence on the same data; handoffs that pass the conversation without need** [`H1-handoff`]
  - Assumption: one model cannot hold every domain. Fix: `rewrite` toward one loop where each specialist's procedure becomes a skill and its actions/validations become tools (deferred when the tool set is large); fold one specialist per finding, the most-used first, measured as one change on an end-to-end eval with a task for every production chain and every rule the agent must not break.
  - Keep when: a sub-agent exists for context isolation, parallel wall-clock, or a permission boundary.
- **Every tool loaded in every session; near-duplicate tools; large pre-fetched context; diagnostics after every edit**
  - Fix: defer rarely used tools once schemas are large, merge near-duplicates or mark the boundary in both descriptions, retrieve just in time. Small facts most turns use (OS, repo state) are class 4.
- **Narrow tools where one general tool (code execution, shell, queries) would do**
  - Fix: `flag` and name the general tool to try; the owner decides. Keep a narrow tool that is a security boundary or UI affordance.

## Group H2 - Per-model settings (class 2; re-set, never removed wholesale)

For each: find it, name the model it was tuned for, re-set it from the target's behaviour notes. If the notes say nothing, leave it and report `measure`.

- **Delegation** [`H2-delegation`]: "use sub-agents" nudges, "do not spawn" rules, spawn limits. A spawn limit is a class 3 value. If there is no limit, the ceiling belongs in code, not prose (`measure`). Policy in the lead's prompt never reaches a sub-agent's own loop. A standing mandate ("always hand searches to a sub-agent") is rewritten into when delegation pays and when to work directly, never into a ban. Code that starts a sub-agent for every task regardless of size: `rewrite` so the model may call it as a tool.
- **Verification** [`H2-verification`]: "verify your work" lines, a bolt-on evaluator stage. A model that verifies unprompted doubles the checking. Written-criteria checks and deterministic or safety checks are never this pattern.
- **Progress updates** [`H2-progress`]: cadence, "don't narrate" suppressors. Keep facts (what the user can see, how output renders); re-set only style.
- **Autonomy** [`H2-autonomy`]: "keep going" appends, "report and stop" exceptions. Pair each push with its stop condition scoped to the model it was measured on. A stop/ask-first rule scoped to destructive, hard-to-reverse, permissioned or shared-system actions is a permission boundary (keep list); if it also covers other actions, `flag` and name how to narrow it. Never remove it.
- **Tool-use triggers and batching** [`H2-batching`]: "after each edit run the linter", "call independent tools in parallel". Keep only as a literal condition the target still needs; measure the multi-call-turn share before adding a batching reminder.

## Group H3 - Mechanics that break on newer models (mostly class 3)

- **Turn/step/tool-call/wall-clock caps sized for an older model; run-ending limits the model never sees; request timeouts** [`H3-turn-cap`, `H3-timeout`]: `measure` the steps-per-task distribution and call durations on the target; record a capped run as "capped", a cut call as "timed out", never as failed or finished. Propose showing the model a limit it cannot see as a change to test. `rewrite` long calls to stream; `flag` an idle timer that ignores stream keep-alives. A client left on the SDK default timeout is not this pattern.
- **`effort`/`reasoning_effort` carried over from the previous model, one value for every route, or changed at top level mid-conversation** [`H3-effort-max-tokens`]: level names do not mean the same thinking across models. `measure`: a sweep on the target with cost per completed task. A top-level change mid-conversation can re-bill the cached prefix.
- **`max_tokens` set low to save cost, or sized for thinking-off or a previous tokenizer** [`H3-effort-max-tokens`]: `measure` the count of runs ending on the token limit as their own failure class. It is a backstop, not the limit a reply should hit. No new value from the audit.
- **Thinking disabled or a pinned thinking budget; a "you thought too long" cap that drops partial thinking** [`H3-thinking-config`]: may be rejected by the target API or edit history. `rewrite` only the rejected field, in the form the target's docs name (confidence **high** when the docs say the configuration errors).
- **History edits between requests: keep-tail compaction, spliced summaries, system-prompt rewrites, edited tool arrays, stripped reminders or reasoning blocks** [`H3-history-edit`]: editing earlier turns can invalidate reasoning blocks bound to the conversation that produced them and restarts the cache. Prefer append-only history, a fresh request that starts from one summary, or provider-side compaction/context editing.
- **Remaining-context countdown shown while the harness compacts** [`H3-token-countdown`]: the model may wrap up early. Remove the countdown and say once that compaction is on. A budget the model should plan around is a different case: use the provider's supported budget feature if the target docs allow it.
- **Token budget shown to the model, unenforced, below the API minimum, or one default for every task** [`H3-task-budget`]: `measure` the share of sub-agents stopping on the budget, how often the lead relaunches one and task length; size from the 99th percentile of spend then test up/down. `add` a way to continue (resume a stopped sub-agent) and a "capped" record when a lead budget is used up. `re-set` to the API minimum only when the target docs state a minimum, the harness shows but does not enforce a budget below it, and no measurement is recorded.
- **Harness-written reminders concatenated into tool results or repeated on every result** [`H3-tool-result-injection`]: text in a tool result carries tool-result trust; the model may treat it as injected content and narrate it. `rewrite` as a system-level/mid-conversation message if the target supports it, otherwise as the fallback the target's docs name. Not this pattern: markers that label retrieved content as untrusted (keep list), or an elapsed-time clock.
- **Forced re-extraction call after the model already decided (forced tool choice, strict schema) with a retry loop** [`H3-forced-tool-choice`]: an extra full-context request per task; read the decision from the tool calls the model made.
- **Long-running tool exposed as fire-then-poll, or a description promising a notification the harness never sends** [`H3-poll`]: `rewrite` to a real completion path (a wait tool); never describe an unsent notification.
- **Guard denial text that says a person can approve when nobody is there, or extends the denial to routes the policy allows** [`H3-denial-wording`]: `rewrite` the wording only (never the guard or outcome): say what was blocked and why, name another route only where a written policy allows it, mention approval only where someone can give it in time. Where nothing written allows another route, `flag`.
- **Security guardrail that relies on the model not doing something (reachable credentials, injection defence that depends only on ignoring retrieved text, an action barred only in a prompt)** [`H3-behavioral-guardrail`]: add a structural boundary (proxy/vault, gated tool); never remove the behavioural layer. Report it even if the request did not ask about security, by `file:line`, without opening secrets.

## Group H4 - Problems on any model (check every audit)

- **Cache-breaking habits**: timestamp/ID in the system prompt, tool lists in varying order, cache TTL shorter than the gap between turns, model switched mid-conversation [`H4-cache-breaker`]. A date set once per run where the target asks for it is not this pattern.
- **Silent truncation and swallowed errors**: tool output or policy text truncated with no marker; a fixed error string; a caught error returned as success; an empty search with no note; an unreported rate limit [`H4-silent-truncation`, `H4-swallowed-error`]. Fix: visible markers, page-through storage for large output, errors that say what failed and what to do, with the provider's error flag. Leave the rate limit as is (class 3).
- **Per-line overhead** in large tool results (line numbers, repeated absolute paths, colour codes, progress bars) [`H4-line-overhead`]; check the trimmed format on a task that depends on it.
- **Tools described in the prompt and calls parsed from reply text** [`H4-text-tool-parse`]: `rewrite` the target-provider route to native tool calling; delete the parser and retry only where no other route uses them; label behavioural.
- **Compaction trigger below the API default or close to the fixed part of each request** [`H4-compaction-trigger`]: every compaction is an extra model call and can drop something needed. `re-set` to the default **only** when the target docs state it, the harness counts tokens, the trigger is below it and no target measurement exists; remove only the trigger setting where the API applies its default. Where the trigger is computed from an assumed window constant, compare against the default directly and report the constant as its own finding. If a countdown is also shown, the two hunks are measured as one change (`paired_with`).
- **`end_turn` reply with no text and no tool call accepted as done** [`H4-end-turn`]: common cause is harness text appended after tool results every step. `add` a branch that keeps the empty reply out of history and records "empty reply".
- **What the model is told differs from what the harness does** (untrue or contradicted sentence; an event handled silently): `rewrite` the sentence to match code or `add` a message; `flag`, never rewrite, a ban the code does not enforce.
- **Start/resume code with non-idempotent side effects** (append to a kept file, overwrite newer files, create a once-per-session branch/issue/row, re-inject text already present) [`H4-resume-side-effect`]: make a repeat harmless or run only for a new session. A log meant to record every start is not this pattern.

## Worth adding (only where the case holds; Tuned for "none - a missing piece")

- **A way for an unattended agent to report a broken task or environment**: one tool, fixed acknowledgement, reports sent where a person reads them, never a secret value. `add`, medium confidence.
- **The date or elapsed time**, only where the task turns on dates and nothing shown gives the fact, or where finishing sooner matters, runs are long and no clock is shown. Report each as its own `add` finding. Check score as well as time: under time pressure the model may verify less.
