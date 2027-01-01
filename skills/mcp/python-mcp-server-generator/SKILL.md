---
name: python-mcp-server-generator
description: >-
  Use when creating a new Model Context Protocol (MCP) server in Python, or exposing Python functions,
  an API, or a database to AI clients as MCP tools. Makes a uv project on the MCP Python SDK v2
  (MCPServer) with typed tools, in-memory tests, a launch check, and client configuration. Also use
  when a generated server fails with "No module named 'mcp.server.fastmcp'".
version: "2.0.0"
license: MIT
source: "https://github.com/github/awesome-copilot"
attribution: "github/awesome-copilot by GitHub Community"
compatibility: "uv, Python 3.11 or later, and network access to install packages. The MCP Inspector also needs Node.js."
---

> **Attribution:** Sourced from [github/awesome-copilot](https://github.com/github/awesome-copilot) by [GitHub Community](https://github.com/github), licensed MIT. Modified for this collection.

# Python MCP Server Generator

Create an MCP server in Python with the official [MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk) v2. The server speaks specification revision [2026-07-28](https://modelcontextprotocol.io/specification/2026-07-28) and still answers clients that use earlier revisions.

## When to Use

- The user wants a new MCP server in Python, local (stdio) or remote (Streamable HTTP).
- Python functions, an API, or a database must become MCP tools.
- A server written from older examples fails with `No module named 'mcp.server.fastmcp'`.

Do not use it for an MCP client or a server in another language. If the project already pins `mcp<2`, stay on that line unless the user asks to migrate; the templates below do not run there.

**Related skills:** `mcp-server-build-and-evaluation` (tool design for an external API, both SDK lines, model evaluation), `mcp-server-builder` (scaffold from an OpenAPI file), `fastmcp` (the separate `fastmcp` package), `typescript-mcp-server-generator`.

## Workflow

- [ ] Step 1: Create the project.
- [ ] Step 2: Write the server.
- [ ] Step 3: Write the tests and run them until they pass.
- [ ] Step 4: Configure the client and check the exact launch command.

### Step 1: Create the project

```bash
uv init --app --no-package project-name
cd project-name
uv add "mcp[cli]>=2,<3"
uv add --dev pytest
```

Delete the generated `main.py`; the server goes in `server.py`.

- Without `--no-package`, uv can make a `src/` layout, and the tests cannot import `server.py`.
- `uv init` already writes `.gitignore`.
- Add every other library the tools import with `uv add`. SDK v2 does not install `httpx`.

### Step 2: Write the server

Start from this template in `server.py`:

```python
from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

mcp = MCPServer("Demo", version="0.1.0")


@mcp.tool()
def divide(a: float, b: float) -> float:
    """Divide a by b."""
    if b == 0:
        raise ToolError("b must not be zero.")
    return a / b


if __name__ == "__main__":
    mcp.run()  # stdio is the default transport
```

Then change it for the request:

1. Replace `divide` with the tools the user needs.
2. Give each tool full type hints and a docstring. The hints become the input schema, the docstring becomes the description the model reads.
3. Return a Pydantic model or a `TypedDict` when the client needs machine-readable data. The return type becomes the output schema.
4. Use `async def` for I/O. The SDK runs a sync tool on a worker thread.
5. Mark a read-only tool with `@mcp.tool(annotations=ToolAnnotations(read_only_hint=True))` (from `mcp.types`), a destructive one with `destructive_hint=True`.
6. Add resources (`@mcp.resource("users://{user_id}")`) and prompts (`@mcp.prompt()`) only when the user asks for them.
7. Read credentials from environment variables. Never put them in code, logs, or tool output.

Use stdio by default. Read [references/streamable-http.md](references/streamable-http.md) only for a remote or HTTP server.

### Step 3: Write the tests

Put `test_server.py` next to `server.py`. Cover each tool and each `ToolError`:

```python
import pytest

from mcp import Client

from server import mcp


@pytest.mark.anyio
async def test_divide():
    async with Client(mcp) as client:
        result = await client.call_tool("divide", {"a": 6, "b": 3})
        assert result.structured_content == {"result": 2.0}


@pytest.mark.anyio
async def test_divide_by_zero():
    async with Client(mcp) as client:
        result = await client.call_tool("divide", {"a": 1, "b": 0})
        assert result.is_error
        assert "must not be zero" in result.content[0].text
```

- The in-memory `Client` needs no subprocess and no port. It connects with revision 2026-07-28.
- `mcp` installs `anyio`, which supplies the `anyio` marker. Do not add `pytest-asyncio`.

Run `uv run pytest`. On a failure, fix the server or the test and run it again. Continue only when all tests pass.

### Step 4: Configure the client and check the launch command

For VS Code, write `.vscode/mcp.json`:

```json
{
  "servers": {
    "demo": {
      "type": "stdio",
      "command": "uv",
      "args": ["--directory", "/absolute/path/to/project", "run", "server.py"]
    }
  }
}
```

For Claude Desktop, put the same `command` and `args` in `claude_desktop_config.json`, below the `mcpServers` key. If the app does not find `uv`, use its absolute path.

Do not rely on `uv run mcp install server.py` for a server that has its own dependencies. The command it writes installs only `mcp`, so the server stops at its first other import and the client reports a closed connection. `-e .` does not help, because this flat project does not build as a package. If the user wants that command, name each dependency: `uv run mcp install server.py --with httpx`.

The tests do not cover the launch command, so check it once. Save this as `check_launch.py`, set the real path, and run `uv run check_launch.py`:

```python
import asyncio

from mcp import Client
from mcp.client.stdio import StdioServerParameters, stdio_client

COMMAND = "uv"
ARGS = ["--directory", "/absolute/path/to/project", "run", "server.py"]


async def main():
    # cwd="/" shows that the command does not depend on the current folder
    async with Client(stdio_client(StdioServerParameters(command=COMMAND, args=ARGS, cwd="/"))) as client:
        print([tool.name for tool in (await client.list_tools()).tools])


asyncio.run(main())
```

It must print the tool names. Then tell the user:

- `uv run server.py` starts the stdio server. It waits for a host on stdin and prints nothing.
- `uv run mcp dev server.py` opens the MCP Inspector, which needs Node.js.

## Gotchas

Do not copy SDK v1 examples. Most published examples still use v1.

- SDK v2 removed `FastMCP` and `mcp.server.fastmcp`. Use `from mcp.server import MCPServer`.
- Import `Context`, `Image`, `Audio`, `Resolve`, `Elicit`, `Message`, `UserMessage`, and `AssistantMessage` from `mcp.server.mcpserver`.
- Give the server name as the first `MCPServer` argument and everything else as keyword arguments.
- Set `version`. Without it the server reports an empty version.
- Give transport options (`host`, `port`, `json_response`, `stateless_http`, `transport_security`) to `run()`, not to `MCPServer(...)`.
- SDK v2 types use snake_case fields: `read_only_hint`, `structured_content`, `is_error`.
- Raise `ToolError` for an error the model must read. For any other exception the model gets only `Error executing tool <name>`.
- Do not raise `MCPError` for a tool failure. The client gets a protocol error instead of a tool result.
- In a stdio server, stdout is the protocol channel. Do not call `print()`. Log to stderr with `logging`.
- Do not use `ctx.elicit()`. It fails on a 2026-07-28 connection. To ask the user during a call, annotate a parameter with `Annotated[Model, Resolve(fn)]` and return `Elicit(message, Model)` from `fn`.
- Announce a changed tool list with `await ctx.notify_tools_changed()`.
- Read the lifespan object with `ctx.request_context.lifespan_context`. Each in-memory `Client(mcp)` in a test runs the lifespan again.
- Revision 2026-07-28 deprecates sampling, protocol logging, and roots ([SEP-2577](https://github.com/modelcontextprotocol/modelcontextprotocol/pull/2577)). In a new server, call the LLM provider API directly, use `logging`, and take paths from tool parameters or configuration.

## Done when

- `uv run pytest` passes, with a test for each tool and each `ToolError`.
- `check_launch.py` prints the tool names with the same command the client configuration uses.
- No secret is in the code or the client configuration you commit.

Checked with `mcp` 2.4.1 on Python 3.11 (2027-01-01).
