---
name: typescript-mcp-server-generator
description: >-
  Use when creating a new Model Context Protocol (MCP) server in TypeScript or Node.js, or exposing
  TypeScript code, an API, or a database to AI clients as MCP tools. Makes an npm project on the MCP
  TypeScript SDK 2.x (@modelcontextprotocol/server, zod 4) with Vitest tests over the real transport
  and client configuration.
version: "2.0.0"
license: MIT
source: "https://github.com/github/awesome-copilot"
attribution: "github/awesome-copilot by GitHub Community"
compatibility: "Node.js 22.12 or later on an LTS line (22, 24, or 26), npm, and network access to install packages. The MCP Inspector needs at least Node.js 22.23.4, 24.22.1, or 26.12.1."
---

> **Attribution:** Sourced from [github/awesome-copilot](https://github.com/github/awesome-copilot) by [GitHub Community](https://github.com/github), licensed MIT. Modified for this collection.

# TypeScript MCP Server Generator

Create an MCP server in TypeScript with the official [MCP TypeScript SDK](https://github.com/modelcontextprotocol/typescript-sdk) 2.x. The server speaks specification revision [2026-07-28](https://modelcontextprotocol.io/specification/2026-07-28) and the 2025 `initialize` handshake. The SDK client uses the new revision only when you ask for it with `versionNegotiation`.

## When to Use

- The user wants a new MCP server in TypeScript or Node.js, local (stdio) or remote (Streamable HTTP).
- TypeScript code, an API, or a database must become MCP tools.

Do not use it for an MCP client or a server in another language. If `package.json` already depends on `@modelcontextprotocol/sdk` (v1), stay on that line unless the user asks to migrate; do not mix the two.

**Related skills:** `mcp-server-build-and-evaluation` (tool design for an external API, v1/v2 differences, model evaluation), `mcp-server-builder` (scaffold from an OpenAPI file), `python-mcp-server-generator`.

## Workflow

- [ ] Step 1: Create the project.
- [ ] Step 2: Write the server.
- [ ] Step 3: Write the tests.
- [ ] Step 4: Build and test until everything passes.
- [ ] Step 5: Configure the client.

### Step 1: Create the project

```text
project-name/
├── .gitignore          # node_modules/ and dist/
├── package.json
├── tsconfig.json
├── src/index.ts
└── test/server.test.ts
```

Write `package.json`:

```json
{
  "name": "my-mcp-server",
  "version": "0.1.0",
  "type": "module",
  "bin": { "my-mcp-server": "dist/index.js" },
  "files": ["dist"],
  "scripts": {
    "build": "tsc",
    "dev": "tsx src/index.ts",
    "start": "node dist/index.js",
    "test": "vitest run"
  }
}
```

Write `tsconfig.json`:

```json
{
  "compilerOptions": {
    "target": "es2022",
    "module": "nodenext",
    "moduleResolution": "nodenext",
    "strict": true,
    "types": ["node"],
    "rootDir": "src",
    "outDir": "dist"
  },
  "include": ["src"]
}
```

Install the dependencies:

```bash
npm install @modelcontextprotocol/server@^2 zod@^4.2
npm install -D typescript@^7.0.2 @types/node@^22 tsx vitest@^5.1.2 @modelcontextprotocol/client@^2
```

- `@modelcontextprotocol/server` contains `McpServer` and the stdio entry `@modelcontextprotocol/server/stdio`.
- `@modelcontextprotocol/client` is only for the tests.

### Step 2: Write the server

Start from this template in `src/index.ts`:

```typescript
#!/usr/bin/env node
import { McpServer } from '@modelcontextprotocol/server';
import { serveStdio } from '@modelcontextprotocol/server/stdio';
import * as z from 'zod/v4';

function createServer(): McpServer {
    const server = new McpServer({ name: 'demo', version: '0.1.0' });

    server.registerTool(
        'divide',
        {
            title: 'Divide',
            description: 'Divide a by b.',
            inputSchema: z.object({
                a: z.number().describe('Dividend'),
                b: z.number().describe('Divisor')
            }),
            outputSchema: z.object({ result: z.number() })
        },
        async ({ a, b }) => {
            if (b === 0) {
                return { content: [{ type: 'text', text: 'b must not be zero.' }], isError: true };
            }
            const result = a / b;
            return {
                content: [{ type: 'text', text: JSON.stringify({ result }) }],
                structuredContent: { result }
            };
        }
    );

    return server;
}

void serveStdio(createServer);
console.error('demo MCP server running on stdio');
```

Then change it for the request:

1. Replace `divide` with the tools the user asks for.
2. Give each tool a zod `inputSchema` (`z.object({ ... })`), a `title`, and a `description` that tells the model when to use it.
3. When the client needs machine-readable data, add an `outputSchema`, return the data in `structuredContent`, and repeat it as JSON in a text block for older clients.
4. Mark a read-only tool with `annotations: { readOnlyHint: true }`.
5. Add resources (`registerResource`) and prompts (`registerPrompt`) only when the user asks for them.
6. Read credentials from environment variables. Never put them in code, logs, or tool output.

Keep `createServer` a factory that returns a new server each time. Create API clients and database pools once, at module scope.

Use stdio by default. Read [references/streamable-http.md](references/streamable-http.md) only for a remote or HTTP server.

### Step 3: Write the tests

The test starts the built server as a subprocess and talks to it over the real stdio transport. Cover each tool and each error result in `test/server.test.ts`:

```typescript
import { Client } from '@modelcontextprotocol/client';
import { StdioClientTransport } from '@modelcontextprotocol/client/stdio';
import { afterAll, beforeAll, expect, test } from 'vitest';

let client: Client;

beforeAll(async () => {
    client = new Client({ name: 'test-client', version: '1.0.0' }, { versionNegotiation: { mode: { pin: '2026-07-28' } } });
    await client.connect(new StdioClientTransport({ command: process.execPath, args: ['dist/index.js'] }));
});

afterAll(async () => {
    await client.close();
});

test('negotiates the 2026-07-28 revision', () => {
    expect(client.getNegotiatedProtocolVersion()).toBe('2026-07-28');
});

test('divide', async () => {
    const result = await client.callTool({ name: 'divide', arguments: { a: 6, b: 3 } });
    expect(result.structuredContent).toEqual({ result: 2 });
});

test('divide by zero', async () => {
    const result = await client.callTool({ name: 'divide', arguments: { a: 1, b: 0 } });
    expect(result.isError).toBe(true);
    expect(JSON.stringify(result.content)).toContain('must not be zero');
});
```

- `process.execPath` is the Node.js that runs the tests, which can differ from the `node` in `PATH`.
- Without `pin`, the client uses the 2025 handshake.
- The subprocess does not get your whole environment. Pass the variables the server needs with the `env` option of `StdioClientTransport`.
- For an HTTP server, use the test setup in [references/streamable-http.md](references/streamable-http.md).

### Step 4: Build and test until everything passes

Run `npm run build && npm test`. The tests run `dist/index.js`, so a test without a new build checks old code. On a failure, fix the server or the test and run both again. Continue only when the build and all tests pass.

### Step 5: Configure the client

For VS Code, write `.vscode/mcp.json`:

```json
{
  "servers": {
    "demo": {
      "type": "stdio",
      "command": "node",
      "args": ["/absolute/path/to/project/dist/index.js"]
    }
  }
}
```

For Claude Desktop, put the same `command` and `args` in `claude_desktop_config.json`, below the `mcpServers` key. For HTTP, see [references/streamable-http.md](references/streamable-http.md).

Tell the user:

- `node dist/index.js` starts the stdio server. It waits for a host on stdin and logs to stderr.
- `npx @modelcontextprotocol/inspector node dist/index.js` opens the MCP Inspector for a manual check. See the Node.js versions in `compatibility`.

## Gotchas

Do not copy SDK v1 examples. Most published examples still use v1. To update an existing server, run `npx @modelcontextprotocol/codemod@latest v1-to-v2 .`, search for `@mcp-codemod-error` markers, and read the [upgrade guide](https://ts.sdk.modelcontextprotocol.io/v2/migration/upgrade-to-v2.html).

- Do not install `@modelcontextprotocol/sdk`. That is v1.
- The SDK does not support Zod 3. Use `zod@^4.2` and `z.object({ ... })`. The raw shape `{ name: z.string() }` is deprecated.
- Use `registerTool()`, `registerResource()`, and `registerPrompt()`. The `tool()`, `resource()`, and `prompt()` methods do not exist.
- A tool with an `outputSchema` must return `structuredContent` in each successful result. Otherwise the client gets an output validation error.
- For an error the model must read, return `isError: true` or throw. The message of a thrown `Error` reaches the model, so do not let it carry internals or secrets.
- `McpError` does not exist. The v2 error classes are `ProtocolError`, `SdkError`, and `SdkHttpError`.
- In a stdio server, stdout is the protocol channel. Use `console.error()`, not `console.log()`.
- Revision 2026-07-28 has no sessions. Keep state between calls in handles that the server makes and the model passes as tool arguments.
- Revision 2026-07-28 deprecates sampling, MCP logging, and roots ([SEP-2577](https://github.com/modelcontextprotocol/modelcontextprotocol/pull/2577)). In a new server, call the LLM provider API directly, log to stderr, and take paths from tool arguments or configuration.

### Asking the user during a tool call

`ctx.mcpReq.elicitInput()` fails on a 2026-07-28 request. Return `inputRequired(...)` instead; the client asks the user and calls the tool again:

```typescript
import { acceptedContent, inputRequired } from '@modelcontextprotocol/server';

const Confirm = z.object({ ok: z.boolean() });

// inside the handler: async (args, ctx) => { ... }
const answer = acceptedContent(ctx.mcpReq.inputResponses, 'confirm', Confirm);
if (!answer) {
    return inputRequired({
        inputRequests: { confirm: inputRequired.elicit({ message: 'Delete the table?', requestedSchema: Confirm }) }
    });
}
if (!answer.ok) {
    return { content: [{ type: 'text', text: 'Cancelled by the user.' }], isError: true };
}
```

The answer comes from the client, so treat it as untrusted. If the second call must be tied to the first one, sign the state:

1. At module scope, create one codec: `createRequestStateCodec({ key, bind })`. Load a `key` of at least 32 bytes from the configuration, the same on every server process. `bind` returns the user and `ctx.mcpReq.method`.
2. Pass `requestState: { verify: codec.verify }` in the `McpServer` options.
3. Return `requestState: await codec.mint({ tool, ...importantArguments }, ctx)` inside `inputRequired(...)`.
4. On the second call, read `ctx.mcpReq.requestState()` and refuse if the tool or the arguments differ.

The codec signs the state but does not encrypt it. Do not put secrets in it.

## Done when

- `npm run build && npm test` passes, with a test for each tool and each error result.
- The client configuration points to the built `dist/index.js` with an absolute path.
- `.gitignore` covers `node_modules/` and `dist/`, and no secret is in the code or the configuration you commit.

Checked with `@modelcontextprotocol/server` 2.6.0, zod 4.6.7, TypeScript 7.1.2, and Vitest 5.1.2 on Node.js 22.22.3 (2027-01-01).
