# TypeScript MCP server (SDK v2)

Adapted and condensed from the v2 TypeScript guide in [anthropics/skills](https://github.com/anthropics/skills/tree/ca45fc496a3436251f191354091d557da31c15b5/skills/mcp-builder) (Apache-2.0); see `NOTICE`. The server and self-check below were compiled with `tsc` and run against `@modelcontextprotocol/server` 2.6.0 (see "Verified" at the end). Full SDK docs index: `https://ts.sdk.modelcontextprotocol.io/v2/llms.txt` (each page also at its `.md` URL).

## Choose the SDK line before writing code

- **v2** `@modelcontextprotocol/server` (npm `latest` 2.6.0 on 2026-12-29): use for new servers. Node 20.3+.
- **v1** `@modelcontextprotocol/sdk` (npm `latest` 1.32.3): bug and security fixes only. Keep it only when the project's `package.json` already depends on it. Then tell the user once that v2 exists and that `npx @modelcontextprotocol/codemod@latest v1-to-v2 .` migrates, and continue with v1 unless asked to migrate. Do not mix the two lines in one project.

| v1 (`@modelcontextprotocol/sdk`) | v2 |
|---|---|
| `…/sdk/server/mcp.js` | `@modelcontextprotocol/server` |
| `…/sdk/server/stdio.js`, `new StdioServerTransport()` + `server.connect()` | `serveStdio(createServer)` from `@modelcontextprotocol/server/stdio` |
| `zod ^3`, `import { z } from "zod"` | `zod ^4.2.0`, `import * as z from "zod/v4"` |
| `inputSchema: { q: z.string() }` (raw shape) | `inputSchema: z.object({ q: z.string() })` |
| `server.tool/resource/prompt(...)` | `registerTool/registerResource/registerPrompt` |
| per-request `StreamableHTTPServerTransport` + `express.json()` | `createMcpHandler(createServer)` + `createMcpExpressApp()` + `toNodeHandler()` |
| `extra.signal`, `extra.authInfo` | `ctx.mcpReq.signal`, `ctx.http?.authInfo` |
| `McpError`, `ErrorCode` | `ProtocolError`, `ProtocolErrorCode` |

## Project

```
{service}-mcp-server/   package.json  tsconfig.json  README.md
  src/index.ts          # createServer() factory + transport choice (split into api.ts / tools/ as it grows)
  scripts/smoke.ts      # self-check client
  dist/                 # build output, entry dist/index.js
```

```json
{
  "name": "example-mcp-server", "version": "1.0.0", "type": "module",
  "bin": { "example-mcp-server": "dist/index.js" }, "files": ["dist"],
  "scripts": { "build": "tsc", "start": "node dist/index.js", "smoke": "tsx scripts/smoke.ts" },
  "engines": { "node": ">=20.3" },
  "dependencies": {
    "@modelcontextprotocol/express": "^2.0.3", "@modelcontextprotocol/node": "^2.1.3",
    "@modelcontextprotocol/server": "^2.6.0", "express": "^5.1.0", "zod": "^4.2.0"
  },
  "devDependencies": {
    "@modelcontextprotocol/client": "^2.6.0", "@types/express": "^5.0.0", "@types/node": "^22.0.0",
    "tsx": "^4.19.2", "typescript": "^5.9.3"
  }
}
```

`tsconfig.json`: `target`/`lib` ES2022, `module`/`moduleResolution` Node16, `strict`, `esModuleInterop`, `skipLibCheck`, `outDir ./dist`, `rootDir ./src`, `include ["src/**/*"]`. A stdio-only server drops `express`, `@types/express` and the two adapter packages. Keep `zod` at `^4.2.0` or later: Zod 3 is unsupported and Zod 4.0 to 4.1 schemas can fail to type-check in `registerTool`.

## Rules the example follows

- **Factory.** `createServer()` builds a fresh `McpServer` and registers everything on it. `serveStdio` calls it once; `createMcpHandler` calls it per HTTP request. A module-level shared instance passes one-request-at-a-time tests and fails under concurrency (`-32603`). Put API clients and caches at module scope, outside the factory.
- **Tool design.** `snake_case` with a service prefix, a `title`, a `description` that says when to use a sibling instead, `z.strictObject` inputs with `.describe()` text, and truthful `annotations`. Annotations are hints and never change how the SDK runs the tool.
- **Errors.** Throwing inside a handler becomes an `isError: true` result whose text is the message; word it as the next step. Arguments that fail validation never reach the handler.
- **Output.** Markdown by default, JSON on request. Declare `outputSchema` only on tools that always return JSON, and then always return matching `structuredContent` plus the same data as JSON text.
- **Size.** Cap with `CHARACTER_LIMIT` by returning fewer items so `next_offset` stays correct; never cut text.
- **stdout is the protocol** in a stdio server: log with `console.error`.
- **HTTP.** `createMcpExpressApp()` validates `Host` and `Origin` on localhost binds (DNS-rebinding protection); bind `127.0.0.1`; when exposed beyond localhost name `allowedHosts` and put `requireBearerAuth` (with `expectedResource`) in front of the route. The handler verifies no tokens itself.

## Server

Save as `src/index.ts` (the shebang must be its first line):

```typescript
#!/usr/bin/env node
import { createMcpExpressApp } from "@modelcontextprotocol/express";
import { toNodeHandler } from "@modelcontextprotocol/node";
import { createMcpHandler, McpServer } from "@modelcontextprotocol/server";
import { serveStdio } from "@modelcontextprotocol/server/stdio";
import * as z from "zod/v4";

const API_BASE_URL = process.env.EXAMPLE_API_BASE_URL ?? "https://api.example.com/v1";
const API_KEY = process.env.EXAMPLE_API_KEY;
const CHARACTER_LIMIT = 25_000;

if (!API_KEY) {
  console.error("EXAMPLE_API_KEY environment variable is required");
  process.exit(1);
}

function httpErrorMessage(status: number): string {
  switch (status) {
    case 401: return "The Example API rejected the key. Check EXAMPLE_API_KEY.";
    case 403: return "Permission denied: this key cannot access that resource.";
    case 404: return "Not found. example_search_users returns valid user IDs.";
    case 429: return "Rate limit exceeded. Wait a minute, then retry with a smaller limit.";
    default: return `The Example API returned HTTP ${status}.`;
  }
}

// The only place that talks to the upstream API: auth, cancellation, timeout, error mapping
async function apiRequest<T>(path: string, params: Record<string, string | number>, signal: AbortSignal): Promise<T> {
  const url = new URL(`${API_BASE_URL}/${path}`);
  for (const [key, value] of Object.entries(params)) url.searchParams.set(key, String(value));
  let response: Response;
  try {
    response = await fetch(url, {
      headers: { Authorization: `Bearer ${API_KEY}`, Accept: "application/json" },
      signal: AbortSignal.any([signal, AbortSignal.timeout(30_000)])
    });
  } catch (error) {
    if (error instanceof DOMException && error.name === "TimeoutError") {
      throw new Error("The Example API did not respond within 30 seconds. Narrow the query and retry.");
    }
    throw error;
  }
  if (!response.ok) throw new Error(httpErrorMessage(response.status));
  return (await response.json()) as T;
}

const UserSchema = z.object({ id: z.string(), name: z.string(), email: z.string() });
type User = z.infer<typeof UserSchema>;
const UserPageSchema = z.object({ users: z.array(UserSchema), total: z.number() });
const READ_ONLY = { readOnlyHint: true, destructiveHint: false, idempotentHint: true, openWorldHint: true };

function createServer(): McpServer {
  const server = new McpServer({ name: "example-mcp-server", version: "1.0.0" });

  server.registerTool(
    "example_search_users",
    {
      title: "Search Users",
      description: `Search Example users by name or email. Returns one page; when has_more is true call again with next_offset.
Use example_get_user instead when you already have a user ID.`,
      inputSchema: z.strictObject({
        query: z.string().min(2).max(200).describe("Text to match against user names and emails"),
        limit: z.number().int().min(1).max(100).default(20).describe("Maximum users to return"),
        offset: z.number().int().min(0).default(0).describe("Matches to skip, for pagination"),
        response_format: z.enum(["markdown", "json"]).default("markdown").describe("'markdown' for readable text, 'json' for structured data")
      }),
      annotations: READ_ONLY
    },
    async ({ query, limit, offset, response_format }, ctx) => {
      const data = UserPageSchema.parse(await apiRequest<unknown>("users/search", { q: query, limit, offset }, ctx.mcpReq.signal));
      const render = (users: User[]) => {
        const nextOffset = offset + users.length;
        const hasMore = data.total > nextOffset;
        const page = { total: data.total, count: users.length, offset, users, has_more: hasMore, ...(hasMore ? { next_offset: nextOffset } : {}) };
        if (response_format === "json") return { page, text: JSON.stringify(page, null, 2) };
        const lines = [`# Users matching '${query}' (${users.length} of ${data.total})`, ...users.map(u => `- ${u.name} (${u.id}) <${u.email}>`)];
        if (hasMore) lines.push(`More results: call again with offset=${nextOffset}.`);
        return { page, text: lines.join("\n") };
      };
      let users = data.users;
      let result = render(users);
      while (users.length > 1 && result.text.length > CHARACTER_LIMIT) {
        users = users.slice(0, Math.ceil(users.length / 2));
        result = render(users);
      }
      return response_format === "json"
        ? { content: [{ type: "text", text: result.text }], structuredContent: result.page }
        : { content: [{ type: "text", text: result.text }] };
    }
  );

  server.registerTool(
    "example_get_user",
    {
      title: "Get User",
      description: "Get one Example user by ID. Use example_search_users to find IDs.",
      inputSchema: z.strictObject({ user_id: z.string().min(1).describe("User ID, e.g. 'U123'") }),
      outputSchema: UserSchema,
      annotations: READ_ONLY
    },
    async ({ user_id }, ctx) => {
      const user = UserSchema.parse(await apiRequest<unknown>(`users/${encodeURIComponent(user_id)}`, {}, ctx.mcpReq.signal));
      return { content: [{ type: "text", text: JSON.stringify(user, null, 2) }], structuredContent: user };
    }
  );

  return server;
}

if (process.env.TRANSPORT === "http") {
  const nodeHandler = toNodeHandler(createMcpHandler(createServer));
  const app = createMcpExpressApp(); // express.json() plus Host/Origin checks for localhost
  app.all("/mcp", (req, res) => void nodeHandler(req, res, req.body));
  const port = Number(process.env.PORT ?? 3000);
  app.listen(port, "127.0.0.1", () => console.error(`example-mcp-server listening on http://127.0.0.1:${port}/mcp`));
} else {
  serveStdio(createServer);
  console.error("example-mcp-server running on stdio");
}
```

For resources (`registerResource`, `ResourceTemplate`), prompts (`registerPrompt`, `completable`), list-changed notifications, progress, elicitation and OAuth, load the matching SDK example from `https://github.com/modelcontextprotocol/typescript-sdk/tree/main/examples` instead of guessing the API.

## Self-check (run after every change)

```typescript
// scripts/smoke.ts  (npm run build && npm run smoke)
import { strict as assert } from "node:assert";
import { Client } from "@modelcontextprotocol/client";
import { getDefaultEnvironment, StdioClientTransport } from "@modelcontextprotocol/client/stdio";

const client = new Client({ name: "smoke-test", version: "1.0.0" });
await client.connect(
  new StdioClientTransport({
    command: "node",
    args: ["dist/index.js"],
    // the child gets only a safe default environment; pass the server's own variables explicitly
    env: { ...getDefaultEnvironment(), EXAMPLE_API_KEY: process.env.EXAMPLE_API_KEY ?? "", EXAMPLE_API_BASE_URL: process.env.EXAMPLE_API_BASE_URL ?? "" }
  })
);

const { tools } = await client.listTools();
assert.deepEqual(tools.map(tool => tool.name).sort(), ["example_get_user", "example_search_users"]);
assert.ok(tools.every(tool => tool.annotations?.readOnlyHint === true), "read-only tools must say so");

const search = await client.callTool({ name: "example_search_users", arguments: { query: "ada", limit: 2, response_format: "json" } });
assert.ok(!search.isError, `search failed: ${JSON.stringify(search.content)}`);
const page = search.structuredContent as { users: { id: string }[] };
assert.ok(Array.isArray(page.users), "search should return a users array");

const invalid = await client.callTool({ name: "example_search_users", arguments: { query: "a" } });
assert.equal(invalid.isError, true, "a one-character query must be rejected as a tool error");

await client.close();
console.error("Smoke test passed");
```

Point `EXAMPLE_API_BASE_URL` at a local stub or sandbox, never at production data. For an HTTP server start it (`TRANSPORT=http npm start`) and connect with `StreamableHTTPClientTransport` from `@modelcontextprotocol/client`. For manual exploration: `npx @modelcontextprotocol/inspector node dist/index.js`.

## Migrating an existing v1 server

```bash
npx @modelcontextprotocol/codemod@latest v1-to-v2 .
grep -rn '@mcp-codemod-error' .      # places the codemod could not rewrite safely
npx tsc --noEmit
```

Then check `zod` is `^4.2.0` or later, run the self-check and the evaluation. Guide: `https://ts.sdk.modelcontextprotocol.io/v2/migration/upgrade-to-v2.md`.

## Checklist

- [ ] `package.json` depends on `@modelcontextprotocol/server` (not `@modelcontextprotocol/sdk`) and `zod ^4.2.0+`; no `@modelcontextprotocol/sdk/...` or `zod/v3` imports
- [ ] `createServer()` returns a new `McpServer` per call; shared clients at module scope
- [ ] Every tool: `title`, usage-aware `description`, strict input schema with `.describe()`, truthful `annotations`
- [ ] List tools paginate (`limit`/`offset`/`next_offset`), responses stay under `CHARACTER_LIMIT`
- [ ] Upstream calls pass `ctx.mcpReq.signal` and a timeout; errors say how to recover
- [ ] Nothing writes to stdout in stdio mode; HTTP keeps Host/Origin validation, bearer auth beyond localhost
- [ ] `npm run build` and the self-check pass
