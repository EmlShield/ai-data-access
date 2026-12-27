// Access method (b): the model reaches the database through an MCP server (ADR-004).
//
// MCP (Model Context Protocol) is a standard way to offer tools to a model: a server offers tools, a
// client asks which ones there are and calls them. Both are here, inside the AI layer, one pair per
// question, and send their messages to each other in memory: no extra process and no open port, so
// MCP clients outside the AI layer can't connect.
//
// The server has no rules of its own. It passes the SQL to the question's SQL session (sql-tool.ts), so
// (b) has the same check, limits and record as (a).

import { createMCPClient } from "@ai-sdk/mcp";
import { InMemoryTransport } from "@modelcontextprotocol/sdk/inMemory.js";
import { McpServer } from "@modelcontextprotocol/sdk/server/mcp.js";
import { RUN_SQL_DESCRIPTION, RUN_SQL_INPUT, type SqlSession } from "./sql-tool.js";

/** The MCP server for one question. */
function createSqlMcpServer(session: SqlSession): McpServer {
  const server = new McpServer({ name: "ai-layer-database", version: "1.0.0" });
  server.registerTool("run_sql", { description: RUN_SQL_DESCRIPTION, inputSchema: RUN_SQL_INPUT }, async ({ sql, search_words }) => ({
    content: [{ type: "text", text: await session.execute(sql, search_words) }],
  }));
  return server;
}

/** Starts the server, connects a client and returns the server's tools. The caller must call close(). */
export async function connectSqlMcp(session: SqlSession) {
  const server = createSqlMcpServer(session);
  const [clientSide, serverSide] = InMemoryTransport.createLinkedPair();
  try {
    await server.connect(serverSide);
    // No retries (the client's default): a call that is sent twice would use up two attempts.
    const client = await createMCPClient({ transport: clientSide, clientName: "ai-layer", maxRetries: 0 });
    return {
      tools: await client.tools(),
      close: async () => {
        await client.close();
        await server.close();
      },
    };
  } catch (error) {
    await server.close();
    throw error;
  }
}
