# Evaluation guide: ten read-only questions and the harness run

Adapted from the evaluation guide in [anthropics/skills](https://github.com/anthropics/skills/tree/ca45fc496a3436251f191354091d557da31c15b5/skills/mcp-builder) (Apache-2.0); see `NOTICE`. The harness (`scripts/mcp_eval.py`) is original to this collection.

## What the evaluation measures

Not how many endpoints the server wraps, but whether a model that knows nothing except the tool list can answer realistic, hard questions with them. A failure is evidence about a tool name, a parameter description, a default, an output size or an error message, OR about the question. Both are findings.

## Hard requirements

1. **Exactly ten** question/answer pairs (`validate` enforces it; `--any-count` waives it for drafts).
2. **Read-only and idempotent.** No question may need a state change, and no answer may depend on one made while answering another question.
3. **Independent.** No question depends on another's answer.
4. **One verifiable answer** compared as a whitespace-normalised, case-sensitive string. State the output format in the question ("Use YYYY-MM-DD", "Answer True or False", "Number only").
5. **Stable.** Based on closed, historical data. Not "currently", "latest", open counts, reactions, replies or membership.
6. **Hard.** Needs several tool calls, pagination, or synthesis; not solvable by keyword-searching a string you put in the question.

## Procedure

1. **Read the API documentation** (not the server code) to learn what data exists. Do not read the server implementation: a question written from the code tests the code's author, not the tool design.
2. **Inspect the tool list** (names, schemas, descriptions) without calling anything. Repeat 1-2 until you can name realistic tasks.
3. **Explore data read-only.** Call only tools marked `readOnlyHint=true`. Use small `limit` values (<10) and pagination; some tools return huge payloads. If you cannot tell whether a tool writes, treat it as a write tool.
4. **Draft ten questions** with these shapes mixed: multi-hop lookup; filter by a time window then aggregate; superlative ("the project with the most ..."); a question needing a different representation than the tool returns (timestamp to date, id to name); an ambiguous-sounding question that still has one answer; a True/False with evidence; a multiple choice.
5. **Solve every question yourself** with the server's read-only tools. Replace any answer that differs from your draft. Delete any pair that turned out to need a write, whose answer is unstable, or that has two defensible answers. Re-count to ten.
6. **Lint:** `python scripts/mcp_eval.py validate evaluation.xml`. Fix every error; read every warning (time-relative wording, list-like answers, dates without a format).

Question and answer craft (keep what works, drop what does not):

| Prefer | Avoid |
|---|---|
| "Among bugs closed in March 2024, which user closed the most? Give their username." | "How many open issues are assigned to engineering?" (changes) |
| Paraphrase: "the initiative about improving customer onboarding" | Quoting the exact title so a keyword search finds it |
| A count, superlative, name, id, boolean or formatted date | A list of ids in any order, free text, a JSON object |
| Closed/historical windows | "Latest", "current", "so far" |
| Answers a human can read (names) with a minority of ids | Ten opaque ids |

## File format

```xml
<evaluation>
  <qa_pair>
    <question>Among bugs reported in January 2024 and marked critical, which assignee resolved the highest share within 48 hours? Give the username only.</question>
    <answer>alex_eng</answer>
  </qa_pair>
  <!-- ten qa_pair elements in total -->
</evaluation>
```

DOCTYPE and ENTITY declarations are rejected. Unknown child elements are rejected.

## Run the harness

Prerequisites: Python 3.10+, `pip install mcp anthropic` (works with `mcp` 1.x and 2.x), a model id you have verified is current for your account, and `ANTHROPIC_API_KEY` for a key created for evaluation (spend limits set; no production scopes). The harness makes paid model calls: ten questions with up to 20 turns each.

Safety preconditions (the run flag `--i-confirm-sandbox` is mandatory and exists to make you state these):
- the server points at disposable or read-only sandbox data;
- its credential is least-privilege (read scope only) and revocable;
- the report is private: it contains model answers and may quote server data.

```bash
# stdio server the harness launches itself; forward secrets by NAME, never as values
export SERVICE_API_KEY=...   # a read-only sandbox key
python scripts/mcp_eval.py run evaluation.xml --model <current-model-id> \
  --stdio-command python --arg service_mcp.py --env-from SERVICE_API_KEY \
  --output-json eval-report.json --output-md eval-report.md --i-confirm-sandbox

# Streamable HTTP server you started yourself; header value read from an env var
python scripts/mcp_eval.py run evaluation.xml --model <current-model-id> \
  --url http://127.0.0.1:3000/mcp --header-from-env Authorization=MCP_EVAL_AUTH --i-confirm-sandbox
```

What the harness does that a naive loop does not:
- exposes only tools with `readOnlyHint=true` (plus `--allow-tool NAME` for tools you have verified read-only yourself); every excluded tool is listed in the report with the reason, and a model call to a non-exposed name is refused locally and counted;
- answers every `tool_use` block in a turn (models call tools in parallel), in order;
- caps turns (`--max-turns 20`), tool time (`--tool-timeout 60`) and result size (`--max-result-chars 50000`, marked `[truncated N characters]` and counted);
- records `no_answer`, `turn_limit` and `model_error` separately from `incorrect`;
- never prints environment or header values; reports are written mode 0600; tool result bodies are omitted from the JSON unless `--include-results`.

The SSE transport is not supported (deprecated in favour of Streamable HTTP). Other model providers need a small adapter whose `create(model=, max_tokens=, system=, messages=, tools=)` returns objects with `.content` blocks and `.stop_reason` in the Anthropic Messages shape.

## Reading the report

| Symptom | First suspect | Action |
|---|---|---|
| `incorrect`, model feedback names a vague parameter | tool description or schema | rewrite the description/field text; rerun |
| `incorrect`, model never paginated | missing `has_more`/`next_offset` or unclear default `limit` | add pagination metadata and say so in the description |
| `incorrect` with different but defensible answer | the question | re-solve by hand; fix or delete the pair |
| `no_answer` | question format unclear, or model ran out of tokens | add the output format to the question; raise `--max-tokens` |
| `turn_limit` | too many calls needed, or a tool returns too little per call | combine/paginate better; reduce question scope |
| truncated results in the tool table | output too large | return fewer items, add filters |
| refused calls | model tried a write tool, or the allowlist is too tight | confirm the exclusion is intended |
| `model_error` | provider fault | rerun; do not count as a tool-design signal |

One run is a single sample of ten tasks with a stochastic model: use it to find defects and to compare a before/after change on the same file, not as a statistically meaningful score. Do not tune the server to the ten questions and then report accuracy as general quality; keep a held-out set of questions if you iterate a lot.

Report to the user: SDK line and version, transport, number of tools exposed/excluded, accuracy with the status breakdown, the concrete tool-design changes the feedback and failures led to, and what was not run (for example a live model run if no key was available).
