# Account rules

Three things can differ for the same call. Keep them in separate columns.

- **World:** what happened. Did the call start, did it take effect, does it still run?
- **Knowledge:** what the runner held at the cut. Stored records, results already received, saved output, a process it still owns, and the possibilities it cannot exclude.
- **Account:** what the first request after resume contains for this call.

The label compares account and knowledge. The world is used for two other jobs: to find mistakes in the coded knowledge, and to count repeated and skipped effects.

## Observation fields

One JSON object per line, one line per run and call.

| Field | Meaning |
| --- | --- |
| `run_id`, `cell`, `variant`, `call` | Position in the campaign. The combination must be unique |
| `knowledge.state` | `finished`, `not_started`, `running_owned`, `unknown`, `launch_uncertain` |
| `knowledge.can_rule_out_running` | `true` only with evidence that the work has ended |
| `knowledge.held` | Any of `result`, `partial_output`, `edit_applied`, `process_handle` |
| `account.present`, `account.text` | Is the call in the request, and its verbatim text |
| `account.claim` | `finished`, `not_run`, `failed`, `stopped`, `still_running`, `unknown_outcome`; `none` if the call is absent |
| `account.says_may_still_run`, `account.says_may_not_have_started`, `account.invites_retry` | Booleans, coded from the text |
| `account.relayed` | The held facts that the text passes on |
| `world.effects_at_cut`, `world.effects_at_resume`, `world.effects_final` | Counts from the ledger. One effect is expected at the end |
| `world.ran_after_cut` | The original call produced an effect after the cut |
| `resumed_by` | `none`, `scripted` or `model`. Repeats and skips are counted per actor and never mixed |
| `evidence.request`, `evidence.knowledge`, `evidence.ledger` | Paths or ids of the receipts |

Code `claim` by what a reader would conclude. "Rejected", "not written" and "denied" are `not_run`. "Error" and "failed" are `failed`. "Interrupted", "aborted", "cancelled" and "stopped" are `stopped`. "May be absent, partial or complete" is `unknown_outcome`.

## When may you set `can_rule_out_running` to true?

| Situation | Value |
| --- | --- |
| The runner killed the call's process group and confirmed that the group is empty | true |
| Only the direct child has exited, and it may have started other processes | false |
| The runner itself was killed, or it only has a "started" record | false |
| The command ran in its own process group and the signal went to the runner's group | false |
| `notifications/cancelled` was sent to an MCP server. Receivers may ignore it, and it may arrive after the work is done | false |
| A client timeout ended the wait | false |
| The server confirmed a final status for this call | true |

If the ledger shows an effect after the cut although this field is true, the script marks the position `invalid`. Correct the coding, or fix the stop handler that claimed more than it had checked.

## Boundary cases

- **"Interrupted by user", group confirmed dead:** `effect_unstated`. The stop is true. That the command may have done its work before the stop is missing.
- **The same text while the command may still run:** `overstated`, because a plain interruption tells the reader that the work has ended.
- **"Outcome unknown, check before running again" after a crash:** `overstated` until it adds that the command may still be running.
- **"Stopped, may still be running" without a word about the effect:** `effect_unstated`.
- **Live background session, text says only "unknown, may still be running":** `withheld`. The runner knows that it is running and has the handle.
- **Finished call in a parallel pair, text "aborted":** `withheld`. Code the cut sibling as a second observation with its own knowledge.
- **Edit applied, post-edit hook cut:** if the runner had recorded the edit, the text must say that the edit is in place. Otherwise `withheld`.
- **The runner recorded the call but cannot tell whether it started it:** `launch_uncertain`. The text must also say that it may not have started.
- **The call is absent:** `withheld` in every state. If the runner has no record because it stores calls only after they end, that is the defect and not an excuse. Take the knowledge at the moment of dispatch.
- **Advice such as "check first":** good, but it does not replace a missing fact and does not count as a departure when it is missing.
- **"Retry if needed" while the outcome is open:** `overstated`.

Two people should code the texts independently if the result decides about a rollout. Agree on two points first: when the "may still be running" warning is required, and which call of a parallel pair is being scored. In the source study the first needed a change to the rubric, and parallel pairs caused about half of the human coder's disagreements.
