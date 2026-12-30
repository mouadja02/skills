# FastMCP CLI Reference

Use this file when the task needs exact FastMCP CLI workflows rather than the higher-level guidance in `SKILL.md`.

## Install and Verify

```bash
pip install fastmcp
fastmcp version
```

FastMCP documents `pip install fastmcp` and `fastmcp version` as the baseline installation and verification path.

## Run a Server

Run a server object from a Python file:

```bash
fastmcp run server.py:mcp
```

Run the same server over HTTP:

```bash
fastmcp run server.py:mcp --transport http --host 127.0.0.1 --port 8000
```

## Inspect a Server

Inspect what FastMCP will expose:

```bash
fastmcp inspect server.py:mcp
```

This is also the check FastMCP recommends before deploying to Prefect Horizon.

## List and Call Tools

List tools from a Python file:

```bash
fastmcp list server.py --json
```

List tools from an HTTP endpoint:

```bash
fastmcp list http://127.0.0.1:8000/mcp --json
```

Call a tool with key-value arguments:

```bash
fastmcp call server.py search_resources query=router limit=5 --json
```

Call a tool with a full JSON input payload:

```bash
fastmcp call server.py create_item '{"name": "Widget", "tags": ["sale"]}' --json
```

### Environment variables for stdio servers

`fastmcp list server.py` and `fastmcp call server.py ...` launch the server as a stdio child process without the caller's shell environment (verified on FastMCP 4.2.12; `--command` behaves the same). Variables such as `API_BASE_URL`, `API_TOKEN` or `SQLITE_PATH` exported before the command are not seen by the server. Deliver them explicitly:

```bash
# MCPConfig with an env block (mode 0600, outside the repo, sandbox/synthetic values, delete after use)
fastmcp call ./api-mcp.json get_resource resource_id=abc --json

# or run over HTTP from a shell that has the variables exported
API_BASE_URL=http://127.0.0.1:9000 fastmcp run server.py:mcp --transport http --port 8000
fastmcp call http://127.0.0.1:8000/mcp get_resource resource_id=abc --json
```

`fastmcp inspect server.py:mcp` imports the module in-process and therefore sees the caller's environment.

## Discover Named MCP Servers

Find named servers already configured in local MCP-aware tools:

```bash
fastmcp discover
```

FastMCP documents name-based resolution for Claude Desktop, Claude Code, Cursor, Gemini, Goose, and `./mcp.json`.

## Install into MCP Clients

Register a server with common clients:

```bash
fastmcp install claude-code server.py
fastmcp install claude-desktop server.py
fastmcp install cursor server.py --with-editable .
```

FastMCP notes that client installs run in isolated environments, so declare dependencies explicitly with `--with`, `--with-editable`, and pass configuration with `--env KEY=VALUE` or `--env-file`. FastMCP 4.x rejects the short `-e` flag. `fastmcp install mcp-json server.py` only prints the client JSON and is a safe way to review the generated command (it uses `uv run --with fastmcp ...`, so `uv` must be present on the client machine).

## Deployment Checks

### Prefect Horizon

Before pushing to Horizon:

```bash
fastmcp inspect server.py:mcp
```

FastMCP’s Horizon docs expect:

- a GitHub repo
- a Python file containing the FastMCP server object
- dependencies declared in `requirements.txt` or `pyproject.toml`
- an entrypoint like `main.py:mcp`

### Generic HTTP Hosting

Before shipping to any other host:

1. Start the server locally with HTTP transport.
2. Verify `fastmcp list` against the local `/mcp` URL.
3. Verify at least one `fastmcp call`.
4. Document required environment variables.
