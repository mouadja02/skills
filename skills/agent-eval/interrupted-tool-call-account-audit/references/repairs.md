# Repairs

Fix from the top. Each step depends on the one before it: a good text does not help a call that is missing from the history.

| Order | Symptom | Smallest fix |
| --- | --- | --- |
| 1 | The call is absent after a crash | Store the call durably **before** it starts (append, flush, fsync). Store the result when it arrives, not at the end of the turn |
| 2 | The call disappears during recovery, rollback or compaction | Never prune a call because it has no result. Give it the unknown-outcome text instead |
| 3 | "Failed", "rejected", "cancelled" without evidence | Build the text from the recorded state. Do not reuse the permission-denied or generic error text |
| 4 | A finished parallel result, saved output or an applied edit is missing | Pass on what is stored |
| 5 | The command survives the stop | Stop the whole process group and confirm that it is empty, or keep the process and pass on its handle |
| 6 | The background-task list is empty although a command survived | Say in the list that commands from before the restart are not included |
| 7 | An unattended runner can be killed at any time | Run commands under a supervisor that ends them when the runner dies |

## Text for a call without a result

Write your own wording. Each text needs the facts below, in this order.

**Handled stop, end confirmed**

> Stopped by the user before a result came back. The command has ended, but it may have taken effect completely or in part. Check the state before you run it again.

**Crash, unhandled signal, timeout or remote call: end not confirmed**

> Outcome unknown: the call was started and no result was stored. It may have taken effect or not, and it may still be running. Wait until it has ended or stop it. Then check the state before you run it again.

**Still running, process owned**

> Still running in background session 7. Read its output or stop it through that session. Do not start the same work again.

Add what applies: saved output, the operation or job id, the name of the status tool, "the file edit is in place, the hook after it did not finish", "it may not have started".

Avoid "retry if needed", "error", "denied" and a bare "aborted". The part about waiting matters: with "may still be running" alone, a model can go on to the next step before the first one has landed.

## Remote calls

An honest text is half of the fix. While a remote write is in flight, "never ran" and "still running" look identical from outside, so a model that checks early finds nothing and repeats the call. The server has to provide the other half:

- a status query for each call or job, named in the text;
- an idempotency key supplied by the caller, so that a repeat has no second effect. See the `durable-agent-workflows` skill.

If neither exists, set `status_query` to `none`. The position stays `partial`, and the tool should not run unattended.

## If you cannot change the runner

- Wrap side-effecting commands in a script that writes its own start and end records to a file, checks that file first, and refuses to start while an earlier run is open.
- Require an operator check of the external state before a resume after a stop.
- Start a new session with a written summary of the verified state instead of resuming.
- A rule in the workspace instructions ("check before you retry") can help, but do not count it as a repair. It competes with the wrong text next to the call.

## Proof of a repair

Re-run the same campaign. Accept the repair only if `compare` shows `repaired` or `still_passing` for every position, and the cleared control still completes the work exactly once.

## Dated examples (checked 2026-12-31)

They show that the problem is common. They are not a statement about your version. Look up the current state of each issue before you cite it.

- openai/codex #70754 (open, codex-cli 0.180.0): a command had finished before the kill, its result was on disk, and the resumed model got only `aborted`. This is `withheld`.
- anomalyco/opencode #59916 (closed as not planned, 1.19.x): the command survived the signal, the resumed model was told that it was interrupted and ran it again. This is `overstated`.
- NousResearch/hermes-agent #160737 (open): a crash between execution and storage can repeat an effect. The report reasons from the code and has no reproduction.
- langchain-ai/langgraph #9185 (closed as not planned, langgraph 1.2.12): resuming after a tool timeout repeated a payment that had been committed. This is a `timeout` cell.
- MCP specification 2025-11-25, cancellation: receivers may ignore a cancellation, and it can arrive after the work is complete.
- arXiv 2612.46686v1 (preprint, one group): in 15 coding harnesses, 144 of 226 scored positions departed from the rule. In controlled sessions with open-weight models, corrected texts plus call retention reduced repeats from 203 of 315 to 11 of 314. With a remote call still in flight, honest text alone left 21 repeats in 29 runs; with a status query there were 0 in 15.
