# Python MCP server (SDK 1.x and 2.x)

Adapted from the Python guide in [anthropics/skills](https://github.com/anthropics/skills/tree/ca45fc496a3436251f191354091d557da31c15b5/skills/mcp-builder) (Apache-2.0); see `NOTICE`. The example below was run against `mcp` 1.30.0 and 2.4.1 on Python 3.12 (check: list tools, one valid call, one invalid call, one 404, one success by ID).

## Pick the SDK line first

| Fact (checked 2026-12-29) | `mcp` 1.x | `mcp` 2.x |
|---|---|---|
| High-level server class | `from mcp.server.fastmcp import FastMCP` | `from mcp.server.mcpserver import MCPServer` (`mcp.server.fastmcp` raises `ModuleNotFoundError`) |
| Run | `server.run("stdio")` / `server.run("streamable-http")` with `server.settings.host/port` | `server.run("stdio")` / `server.run("streamable-http", host=..., port=...)` |
| Client result fields | `inputSchema`, `isError`, `readOnlyHint` | `input_schema`, `is_error`, `read_only_hint` (snake_case attributes) |
| Client HTTP | `streamablehttp_client(url, headers=...)` and `streamable_http_client` | only `streamable_http_client(url, http_client=...)`; build the client with `create_mcp_http_client(headers=...)` |
| Python | 3.10+ | 3.11+ |
| HTTP library pulled in | `httpx` | `httpx2` (install `httpx` yourself if your tools use it) |

Rules:
- New server: use 2.x (`mcp>=2,<3`) unless the project already pins `mcp<2`; do not change an existing project's line without telling the user.
- Keep one import shim at the top of the module so the tool code is identical on both lines (see the example).
- Annotations as a plain dict with camelCase keys (`{"readOnlyHint": True}`) validated on both lines.
- Tool functions take simple typed parameters or a Pydantic model; a type-annotated parameter produces the JSON Schema the model reads.
- Never write to stdout in a stdio server (`print` corrupts the protocol); log to stderr.

## Structure

```
{service}_mcp/
  server.py        # server object, shared client, tools
  README.md        # tools, env vars, how to run, how to evaluate
  evaluation.xml   # produced by references/evaluation-guide.md
```

Server name `{service}_mcp`; tool names `{service}_{verb}_{noun}` in snake_case (see `design-and-sdk-choice.md`).

## Complete example

```python
# service_mcp.py  (run: python service_mcp.py ; env: EXAMPLE_API_KEY, optional EXAMPLE_API_BASE_URL)
import json
import os
import sys
from enum import Enum

import httpx  # pip install httpx (not installed by mcp 2.x)
from pydantic import BaseModel, ConfigDict, Field

try:  # mcp 2.x
    from mcp.server.mcpserver import MCPServer as Server
    from mcp.server.mcpserver.exceptions import ToolError
except ImportError:  # mcp 1.x
    from mcp.server.fastmcp import FastMCP as Server
    from mcp.server.fastmcp.exceptions import ToolError

API_BASE_URL = os.environ.get("EXAMPLE_API_BASE_URL", "https://api.example.com/v1")
API_KEY = os.environ.get("EXAMPLE_API_KEY")
CHARACTER_LIMIT = 25_000
READ_ONLY = {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True}

if not API_KEY:
    sys.exit("EXAMPLE_API_KEY is required")  # message goes to stderr, stdout stays clean

server = Server("example_mcp")


class ResponseFormat(str, Enum):
    MARKDOWN = "markdown"
    JSON = "json"


class SearchUsersInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    query: str = Field(..., min_length=2, max_length=200, description="Text to match against user names and emails")
    limit: int = Field(20, ge=1, le=100, description="Maximum users to return")
    offset: int = Field(0, ge=0, description="Matches to skip, for pagination")
    response_format: ResponseFormat = Field(ResponseFormat.MARKDOWN, description="'markdown' for readable text, 'json' for structured data")


async def api_request(path: str, params: dict | None = None) -> dict:
    """The only place that talks to the upstream API: auth, timeout, error mapping."""
    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            response = await client.get(f"{API_BASE_URL}/{path}", params=params, headers={"Authorization": f"Bearer {API_KEY}"})
            response.raise_for_status()
            return response.json()
    except httpx.HTTPStatusError as exc:
        hints = {
            401: "The Example API rejected the key; check EXAMPLE_API_KEY.",
            403: "Permission denied for this key.",
            404: "Not found. Use example_search_users to find valid IDs.",
            429: "Rate limit exceeded. Wait a minute, then retry with a smaller limit.",
        }
        raise ToolError(hints.get(exc.response.status_code, f"The Example API returned HTTP {exc.response.status_code}.")) from None
    except httpx.TimeoutException:
        raise ToolError("The Example API timed out after 30 s. Narrow the query and retry.") from None


@server.tool(name="example_search_users", annotations=READ_ONLY)
async def example_search_users(params: SearchUsersInput) -> str:
    """Search Example users by name or email. Returns one page; if has_more is true, call again with next_offset.

    Use example_get_user instead when you already have a user ID.
    Examples: "people on the marketing team" -> query="marketing"; "john@acme.com" -> query="john@acme.com".
    """
    data = await api_request("users/search", {"q": params.query, "limit": params.limit, "offset": params.offset})
    users = data["users"]
    while True:  # stay under CHARACTER_LIMIT by returning fewer items, never by cutting text
        next_offset = params.offset + len(users)
        has_more = data["total"] > next_offset
        page = {"total": data["total"], "count": len(users), "offset": params.offset, "users": users,
                "has_more": has_more, "next_offset": next_offset if has_more else None}
        if params.response_format is ResponseFormat.JSON:
            text = json.dumps(page, indent=2)
        else:
            lines = [f"# Users matching '{params.query}' ({len(users)} of {data['total']})"]
            lines += [f"- {u['name']} ({u['id']}) <{u['email']}>" for u in users]
            if has_more:
                lines.append(f"More results: call again with offset={next_offset}.")
            text = "\n".join(lines)
        if len(text) <= CHARACTER_LIMIT or len(users) <= 1:
            return text
        users = users[: max(1, len(users) // 2)]


@server.tool(name="example_get_user", annotations=READ_ONLY)
async def example_get_user(user_id: str) -> str:
    """Get one Example user by ID (for example 'U123'). Use example_search_users to find IDs."""
    return json.dumps(await api_request(f"users/{user_id}"), indent=2)


if __name__ == "__main__":
    print("example_mcp running on stdio", file=sys.stderr)
    server.run("stdio")
```

## What the example demonstrates (and the mistakes it avoids)

- **One failure channel the model can read.** Raise `ToolError` (not `ValueError`): on mcp 2.x any other exception reaches the client only as the text `Error executing tool <name>`, the message is dropped (verified on 2.4.1; mcp 1.30.0 passes ordinary exception text through). `ToolError` returns a result with the error flag set and your message as text on both lines; write the message as the next step ("use X to find IDs"). Do not return `"Error: ..."` strings from a success path where an error flag is available.
- **Validation before the handler.** The Pydantic model rejects a one-character query; the client gets an error result, not a crash. Use `extra="forbid"` so a misspelled argument fails loudly.
- **Pagination metadata** (`has_more`, `next_offset`) in the result, and a hard `CHARACTER_LIMIT` honoured by dropping items, so `next_offset` still points at the first item left out.
- **Annotations are hints.** Set `readOnlyHint` truthfully; the evaluation harness trusts it only to choose which tools to expose, so a lying annotation turns into a write during evaluation.
- **No module-level network I/O**, no secrets in code, key read from the environment and checked at start.

## Verify

```bash
python -m py_compile service_mcp.py
npx @modelcontextprotocol/inspector python service_mcp.py     # list tools, call each read-only tool, call one with bad input
python scripts/mcp_eval.py validate evaluation.xml              # after authoring questions
```

Inspector reads tool lists and calls tools interactively; treat the Inspector UI as a human-driven check, not a regression test. For regressions, write a small client script that starts the server over stdio (see `tests/fixtures/notes_server.py` and `tests/test_mcp_eval.py` in this package for a version-portable pattern).

Quality checklist: names prefixed and snake_case; every tool has a truthful annotation set, a description that says when to use a sibling instead, constrained inputs with field descriptions, pagination on list tools, a size cap, actionable errors, no stdout writes, no secrets in code, and the SDK line stated in the README.
