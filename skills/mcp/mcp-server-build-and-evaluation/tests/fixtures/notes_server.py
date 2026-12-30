#!/usr/bin/env python3
"""Synthetic stdio MCP server used by the package tests (no network, no credentials).

Imports the high-level server class from whichever mcp SDK is installed:
mcp 2.x renamed FastMCP to MCPServer (mcp.server.mcpserver); mcp 1.x keeps mcp.server.fastmcp.
Never writes to stdout except through the protocol.
"""

import json
import sys

try:  # mcp 2.x
    from mcp.server.mcpserver import MCPServer as Server
except ImportError:  # mcp 1.x
    from mcp.server.fastmcp import FastMCP as Server

NOTES = {
    "n1": {"title": "Kickoff", "owner": "ada", "year": 2023},
    "n2": {"title": "Retro", "owner": "grace", "year": 2024},
    "n3": {"title": "Planning", "owner": "ada", "year": 2024},
}
WRITES = {"count": 0}

server = Server("notes_mcp")


@server.tool(
    name="notes_search",
    description="Search notes by title substring. Returns JSON with items, has_more and next_offset.",
    annotations={"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
)
def notes_search(query: str, limit: int = 2, offset: int = 0) -> str:
    hits = [dict(id=k, **v) for k, v in NOTES.items() if query.lower() in v["title"].lower()]
    page = hits[offset : offset + limit]
    more = offset + len(page) < len(hits)
    return json.dumps({"items": page, "has_more": more, "next_offset": offset + len(page) if more else None})


@server.tool(
    name="notes_get",
    description="Get one note by id.",
    annotations={"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
)
def notes_get(note_id: str) -> str:
    if note_id not in NOTES:
        return "Error: unknown note id. Use notes_search to find ids."
    return json.dumps(dict(id=note_id, **NOTES[note_id]))


@server.tool(name="notes_add", description="Add a note. WRITES state.")
def notes_add(title: str) -> str:
    WRITES["count"] += 1
    return f"added {title}; writes so far: {WRITES['count']}"


@server.tool(
    name="notes_dump",
    description="Return a very large text blob (used to test truncation).",
    annotations={"readOnlyHint": True},
)
def notes_dump() -> str:
    return "x" * 200_000


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--http":  # streamable HTTP on 127.0.0.1:<port>
        port = int(sys.argv[2])
        try:  # mcp 1.x keeps host/port in settings
            server.settings.host, server.settings.port = "127.0.0.1", port
            server.run("streamable-http")
        except (AttributeError, ValueError):  # mcp 2.x passes them to run()
            server.run("streamable-http", host="127.0.0.1", port=port)
    else:
        print("notes_mcp running on stdio", file=sys.stderr)
        server.run("stdio")
