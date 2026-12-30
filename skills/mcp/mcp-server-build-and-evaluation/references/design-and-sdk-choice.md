# Design rules and SDK-line decisions

Adapted from the MCP best-practices reference and SKILL.md of [anthropics/skills](https://github.com/anthropics/skills/tree/ca45fc496a3436251f191354091d557da31c15b5/skills/mcp-builder) (Apache-2.0); see `NOTICE`. SDK facts below were read from PyPI, npm and the Inspector README on 2026-12-29; re-check them (`pip index versions mcp`, `npm view @modelcontextprotocol/server version`) before pinning.

## SDK lines at a glance (2026-12-29)

| Language | Current line | Legacy line | Notes |
|---|---|---|---|
| Python | `mcp` 2.4.1 (Python 3.11+): `MCPServer` | `mcp` 1.30.0: `FastMCP` | Import paths, result field names and the HTTP client factory differ; see `python-server.md`. FastMCP the separate project (`fastmcp` on PyPI) is a different package; see the local `mcp/fastmcp` skill. |
| TypeScript | `@modelcontextprotocol/server` 2.6.0 (Node 20.3+, zod 4.2+) | `@modelcontextprotocol/sdk` 1.32.3 | See `typescript-server.md`. |
| Inspector | `@modelcontextprotocol/inspector` 2.21.0 (needs Node `^22.23.4 \|\| ^24.22.1 \|\| >=26.12.1`) | dist-tag `v1-latest` 1.0.10 (Node >=22.7.5) | Not executed in this build. v2 offers web, `--cli` and `--tui` modes; it stores OAuth tokens and stdio `env:` values in the OS keychain when one exists. |

Decision rule: a new server uses the current line of its language. An existing project keeps its line unless the user asks to migrate; say once that a newer line exists. Do not mix lines in one project, and do not copy v1 snippets into a v2 server (or the reverse); most published examples and model training data show the legacy API.

If another local skill in this collection pins an older line (for example a generator that emits `@modelcontextprotocol/sdk` with `zod@3`, or `mcp.server.fastmcp`), follow the project's actual lockfile, not the skill.

## Choose what to build

- **API coverage versus workflow tools.** Prefer composable tools that cover the API well; add a higher-level workflow tool only when a common task otherwise needs many calls or fragile sequencing. When unsure, cover the API first and let the evaluation show which workflow tools are missing.
- **Transport.** stdio for a local server launched by the host (single user, no network). Streamable HTTP for remote or multi-client servers, preferably stateless JSON. Avoid SSE (deprecated). A local HTTP server binds `127.0.0.1`, validates `Host`/`Origin`, and gets bearer auth before it is exposed beyond localhost.
- **Do not build** an OpenAPI-driven scaffold here (use `mcp/mcp-server-builder`), a server in another language (use that language's generator or SDK docs), or an agent-level MCP benchmark (use `agent-eval/mcp-agent-evaluation`).

## Naming

- Python server `{service}_mcp`; TypeScript package and server `{service}-mcp-server`; no versions or dates.
- Tools `snake_case`, `{service}_{verb}_{noun}` (`slack_send_message`, `github_list_issues`). The prefix prevents collisions when several servers are connected. Names must match `^[A-Za-z0-9_-]{1,64}$` to be usable with common model APIs; the evaluation harness excludes tools that do not.

## Tool contract

- The description states what the tool does and returns, when to use a sibling tool instead, and one or two example requests. Descriptions must match actual behaviour.
- Constrained input schemas (Pydantic/Zod) with a description on every field; reject unknown arguments.
- Annotations, truthfully: `readOnlyHint`, `destructiveHint`, `idempotentHint`, `openWorldHint`. They are hints, not security controls: never authorise anything from an annotation alone.
- Response formats: Markdown (readable; display names with ids; formatted dates) by default and JSON on request. If a result carries structured content, also include the same data as JSON text. Declare an output schema only for tools that always return JSON.
- Pagination on every list/search tool: `limit` (default 20-50), `offset` or cursor, and `has_more` / `next_offset` / `total` in the result. A character cap (about 25,000) enforced by returning fewer items.
- Errors: a tool-level error result whose text says what failed and the next step ("use `x_search` to find ids", "retry with a smaller limit"). Protocol-level errors are for malformed requests. Do not leak internals or secrets. In the Python SDK use the SDK's `ToolError`; on 2.x ordinary exceptions lose their message.

## Security

- Credentials from the environment, validated at start, never in code, logs or tool output. Log to stderr (stdout is the stdio protocol).
- Validate paths, URLs, sizes and ranges; no shell interpolation of tool arguments; resolve file paths and reject anything outside the allowed root.
- OAuth 2.1 for remote servers: validate the token audience/resource and scopes on every request.
- Evaluation and Inspector runs use sandbox data and least-privilege credentials. A read-only evaluation is only as safe as the credential behind it.

## Verification order

1. Build/type-check (`npm run build`; `python -m py_compile`).
2. Scripted client self-check: list tools, call each read-only tool with realistic arguments, send one invalid input and assert an error result (patterns in the two language references; they run with no model).
3. Interactive Inspector pass for the human-visible parts (schemas, descriptions, sample outputs).
4. The evaluation (`evaluation-guide.md`): validate the XML, run the harness if a model key and sandbox are available, otherwise stop at validated questions and say the run was not performed.
