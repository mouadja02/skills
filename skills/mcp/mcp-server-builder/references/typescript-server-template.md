# TypeScript MCP Server Template

Targets the `fastmcp` npm package (`npm install fastmcp zod`; verified against fastmcp 4.32.0). Its `FastMCP` class registers tools with `addTool()` and starts with `start()`; it has no `tool()` or `run()` method, and the constructor requires a `version`.

```ts
import { FastMCP } from "fastmcp";
import { z } from "zod";

const server = new FastMCP({ name: "my-server", version: "1.0.0" });

server.addTool({
  name: "list_items",
  description: "List items from upstream service",
  parameters: z.object({
    limit: z.number().optional().describe("Maximum number of items"),
  }),
  execute: async (args) => JSON.stringify({ status: "todo", input: args }),
});

server.start({ transportType: "stdio" });
```

Compile with `tsc` (module `nodenext`, `"type": "module"` in `package.json`) before shipping, and smoke-test the built file with `fastmcp list --command "node dist/server.js"` or an MCP inspector. The official `@modelcontextprotocol/server` SDK uses a different API; do not mix the two.
