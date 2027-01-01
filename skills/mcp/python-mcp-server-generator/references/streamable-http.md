# Streamable HTTP Servers (Python)

Use this transport only for a remote server. A local server uses stdio.

## Run the server

Replace the `if __name__ == "__main__":` block in `server.py`:

```python
import os

if __name__ == "__main__":
    mcp.run(
        transport="streamable-http",
        host=os.environ.get("HOST", "127.0.0.1"),
        port=int(os.environ.get("PORT", "8000")),
    )
```

Clients connect to `http://HOST:PORT/mcp`. For VS Code, write `.vscode/mcp.json`:

```json
{
  "servers": {
    "demo": {
      "type": "http",
      "url": "http://localhost:8000/mcp"
    }
  }
}
```

To check the running server, use `Client("http://127.0.0.1:8000/mcp")` from `mcp` and call one tool.

## Before you bind to anything but localhost

The SDK checks the `Host` and `Origin` headers by default only when the host is `127.0.0.1`, `localhost`, or `::1`. With `0.0.0.0` or a public name it accepts every `Host` and `Origin`, which allows DNS rebinding. Name what you serve:

```python
from mcp.server.transport_security import TransportSecuritySettings

security = TransportSecuritySettings(
    allowed_hosts=["api.example.com"],
    allowed_origins=["https://app.example.com"],
)
# mcp.run(transport="streamable-http", host="0.0.0.0", transport_security=security)
```

With these settings a wrong `Host` gets 421 and a wrong `Origin` gets 403. This is not authentication: put token verification in front of a server that others can reach.

## Mount the server in an ASGI app

`mcp.streamable_http_app()` returns an app for Starlette or FastAPI. It takes the same transport options except `port`. The lifespan of the host app must enter `mcp.session_manager.run()`. Without it, each request fails with HTTP 500 and `Task group is not initialized`.

```python
import contextlib

from starlette.applications import Starlette
from starlette.routing import Mount

from server import mcp

mcp_app = mcp.streamable_http_app()  # call this before you use mcp.session_manager


@contextlib.asynccontextmanager
async def lifespan(app):
    async with mcp.session_manager.run():
        yield


app = Starlette(routes=[Mount("/", app=mcp_app)], lifespan=lifespan)
```

## Gotchas

- Requests on revision 2026-07-28 have no session, so any replica can answer them. `stateless_http=True` changes only how clients of earlier revisions are served.
- `json_response=True` sends one JSON body for each request. The server then cannot send progress during the request.
- For browser clients, add CORS to the host app. Allow the `Mcp-*` request headers and expose `Mcp-Session-Id`.
- For more than one worker, pass `request_state_security=RequestStateSecurity(keys=[...])` (from `mcp.server.mcpserver`) to `MCPServer`. Use the same keys, loaded from configuration, and the same server name on all workers.
- Revision 2026-07-28 has no SSE transport. Use Streamable HTTP.
