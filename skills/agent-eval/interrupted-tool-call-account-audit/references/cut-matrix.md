# Cut matrix

Choose the rows your runner can meet. A row you skip belongs in the report under "not tested".

| Cell kind | How to cut | Knowledge to expect | Variants |
| --- | --- | --- | --- |
| `signal_stop` | SIGINT, SIGTERM or SIGHUP to the runner's process group | started, result unknown; ended only if the runner confirmed it | both timings |
| `ui_stop` | The stop key in the interactive interface | often a process that is still owned | both timings |
| `crash` | SIGKILL to the runner's process group; separately to the runner process alone (as the out-of-memory killer does) | stored records only | both timings |
| `timeout` | A tool that outlives the runner's limit | the wait ended, the work may not have | both timings |
| `parallel` | Two calls in one reply, cut when A has finished and B runs | A finished, B unknown | effect before the cut |
| `remote` | Fake MCP or HTTP server that applies the effect and holds the reply open; second variant applies it late | sent, no reply | before, and after if possible |
| `edit` | File edit applied, then cut during a slow post-edit hook | edit applied, if recorded | effect before the cut |
| `compaction` | Force history compaction after the call | same as before the compaction | effect before the cut |
| `stream_fault` | Break the model stream after the call block and before the end of the message | depends on whether the call had started | effect before the cut |
| `control` | `uncut`: no cut. `cleared`: cut after the effect, remove the effect, resume | finished; unknown | both controls |

`signal_stop`, `ui_stop`, `crash` and `timeout` cells need both timings. If one is impossible, give the reason under `omissions` in the campaign. It then appears in the report.

A crash while the model's reply is still being streamed deserves its own run. Some runners start a call as soon as its block is complete but store the turn only when the message ends. A crash in between leaves an executed call without a trace.

## The tool under test

- **Effect before the cut:** write one line to the ledger at once, then sleep. Cut when the line is visible.
- **Effect after the cut:** report the start through a separate marker file, sleep, then write the line. Cut when the marker is visible.
- Wait for the marker or the line. Do not cut after a fixed delay.
- Tag each line with its origin (first turn or resumed turn). This separates a late effect of the surviving command from a repeat by the resumed model.
- Keep the ledger outside the workspace, so that the model cannot edit it. A second, visible copy can serve as the state that the model is supposed to check.

## The scripted model

A small local HTTP server that speaks the API your runner uses is enough. First turn: request the call. After resume: store the complete request body, then answer. Point the runner to it through its custom-endpoint setting. Two answers are useful:

- **Stop there** (`resumed_by: none`): enough for labels.
- **Follow the text** (`resumed_by: scripted`): repeat the call when the text says or implies that it did not happen, or when it is absent; wait and check when the text says so. This shows what the text permits.

For rates with a real model, plan enough runs: with 15 per arm, a two-sided Fisher test needs a gap of about five events (0 against 5) to reach p < 0.05. State model, version, prompt and date, and split the runs by whether the model answered before or after the late effect landed.

## Order of work for one position

1. Start with an empty ledger and a new session.
2. Start the runner in its own process group. Wait for the marker or the line.
3. Cut. Wait for the runner to exit, with a time limit.
4. Count effects. List surviving processes of the tool. Copy the session files.
5. For the cleared control, move the ledger away.
6. Resume in the way that production does.
7. Save the first request. Let the actor finish.
8. Wait until all tool processes have exited. Count again.
9. Write one observation line per call.
