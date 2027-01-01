# Streamable HTTP Servers (TypeScript)

Use this transport only for a remote server. A local server uses stdio.

## Express server

`createMcpHandler` turns the server factory into a web-standard HTTP handler. `toNodeHandler` adapts it to the `(req, res)` functions of Node.js. `createMcpExpressApp` is `express()` with `express.json()` and DNS rebinding protection. Add the packages:

```bash
npm install @modelcontextprotocol/express@^2 @modelcontextprotocol/node@^2 express@^5
npm install -D @types/express
```

Move `createServer()` and the imports it uses to `src/server.ts`, and export it. In `src/index.ts`, keep the shebang line and replace the rest with:

```typescript
import { createMcpExpressApp } from '@modelcontextprotocol/express';
import { toNodeHandler } from '@modelcontextprotocol/node';
import { createMcpHandler } from '@modelcontextprotocol/server';

import { createServer } from './server.js';

const app = createMcpExpressApp();
const node = toNodeHandler(createMcpHandler(createServer));
app.all('/mcp', (req, res) => void node(req, res, req.body));

const port = Number(process.env.PORT ?? 3000);
app.listen(port, '127.0.0.1', () => console.error(`demo MCP server listening on http://127.0.0.1:${port}/mcp`));
```

`createMcpExpressApp` already parses the JSON body, so pass `req.body` as the third argument.

## Tests

The stdio test does not work for an HTTP server. This setup calls the handler in the test process and opens no port. Add `"declaration": true` to `compilerOptions` in `tsconfig.json`, so that the test gets the types of `createServer`. In `test/server.test.ts`, replace all lines above the first `test(` call with:

```typescript
import { Client, StreamableHTTPClientTransport } from '@modelcontextprotocol/client';
import { createMcpHandler, type McpHttpHandler } from '@modelcontextprotocol/server';
import { afterAll, beforeAll, expect, test } from 'vitest';

import { createServer } from '../dist/server.js';

let client: Client;
let handler: McpHttpHandler;

beforeAll(async () => {
    handler = createMcpHandler(createServer);
    client = new Client({ name: 'test-client', version: '1.0.0' }, { versionNegotiation: { mode: { pin: '2026-07-28' } } });
    await client.connect(
        new StreamableHTTPClientTransport(new URL('http://test.local/mcp'), {
            fetch: (url, init) => handler.fetch(new Request(url, init))
        })
    );
});

afterAll(async () => {
    await client.close();
    await handler.close();
});
```

Keep the other tests. They do not cover `src/index.ts`, so also start the server once and call a tool through its real URL.

## Client configuration

For VS Code, write `.vscode/mcp.json`:

```json
{
  "servers": {
    "demo": {
      "type": "http",
      "url": "http://127.0.0.1:3000/mcp"
    }
  }
}
```

## Before you bind to anything but localhost

`createMcpHandler` does not check `Host` or `Origin`. `createMcpExpressApp()` checks both, but only for its default localhost bind. Name the hosts and the browser origins for any other bind:

```typescript
const app = createMcpExpressApp({
    host: '0.0.0.0',
    allowedHosts: ['api.example.com'],
    allowedOrigins: ['app.example.com']
});
// app.listen(port, '0.0.0.0', ...)
```

- With `host: '0.0.0.0'` alone, the app accepts every `Host` and `Origin` and prints a warning.
- With `allowedHosts` alone, it still accepts every `Origin`.
- `createMcpHandler` does not verify tokens either. Put a token check in front of the route, for example `requireBearerAuth` from `@modelcontextprotocol/express`.

On a runtime with web-standard `Request` and `Response` objects, do the check yourself and then call the handler:

```typescript
import { createMcpHandler, hostHeaderValidationResponse, originValidationResponse } from '@modelcontextprotocol/server';

const handler = createMcpHandler(createServer);

export default {
    async fetch(request: Request): Promise<Response> {
        const rejected =
            hostHeaderValidationResponse(request, ['api.example.com']) ?? originValidationResponse(request, ['app.example.com']);
        return rejected ?? handler.fetch(request);
    }
};
```

The SDK also has adapters for Hono and Fastify. See the [SDK documentation](https://ts.sdk.modelcontextprotocol.io/v2/).

## Gotchas

- The factory runs for each request. Keep it cheap, and create database pools, API clients, and caches once at module scope.
- `createMcpHandler(factory)` also serves 2025 clients, without sessions. To refuse them, use `createMcpHandler(factory, { legacy: 'reject' })`.
- On revision 2026-07-28, each POST needs the `MCP-Protocol-Version` and `Mcp-Method` headers, and `tools/call` also needs `Mcp-Name`. The server answers HTTP 400 with code `-32020` when one is missing or does not match the body. The SDK client sends them. For a browser client, add them to `Access-Control-Allow-Headers`.
- The POST `Content-Type` must be `application/json`. Otherwise the server answers HTTP 415.
- HTTP+SSE, the separate transport from 2024, is deprecated. Streamable HTTP still streams its responses as SSE.
