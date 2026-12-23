// Remote MCP client wiring: connects to the Twiggy MCP server with the user's bearer token
// and exposes its tools to the Vercel AI SDK. Each browser session gets its own MCP client;
// the server is stateless, so no MCP session state survives between requests.
import { createMCPClient, type MCPClient } from '@ai-sdk/mcp';
import type { ToolSet } from 'ai';
import { mcpUrl } from './backend';
import { compactToolResult } from './compact';

export async function connectMcp(token: string): Promise<MCPClient> {
  return createMCPClient({
    transport: {
      type: 'http',
      url: mcpUrl(),
      headers: { Authorization: `Bearer ${token}` },
      // Twiggy is stateless (no Mcp-Session-Id), so there is no session to delete on close.
      terminateSessionOnClose: false,
    },
    clientName: 'twiggy-genie',
    version: '1.0.0',
    // The server speaks classic MCP initialize (Streamable HTTP); skip the newer discovery probe.
    protocolVersionDiscovery: false,
    initializationOptions: { timeout: 20000 },
    onUncaughtError: (error) => console.error('[genie:mcp] uncaught error', error),
  });
}

type CallToolResultLike = {
  structuredContent?: unknown;
  content?: Array<{ type?: string; text?: string }>;
  isError?: boolean;
};

/**
 * The MCP client returns the raw CallToolResult ({content: [...], structuredContent: {...}}).
 * Twiggy tools return a single typed JSON object; hand the model just that object so it does not
 * read every payload twice (content text + structuredContent).
 */
export function unwrapToolResult(result: unknown): unknown {
  if (result && typeof result === 'object') {
    const r = result as CallToolResultLike;
    if (r.structuredContent !== undefined) return r.structuredContent;
    if (Array.isArray(r.content)) {
      const text = r.content
        .filter((c) => c?.type === 'text' && typeof c.text === 'string')
        .map((c) => c.text)
        .join('\n');
      try {
        return JSON.parse(text);
      } catch {
        return { text };
      }
    }
  }
  return result;
}

type RawMcpTool = {
  description?: string;
  inputSchema: unknown;
  // The AI SDK passes its own execution options (abortSignal, messages, toolCallId, ...) straight through.
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  execute?: (input: unknown, options?: any) => Promise<unknown>;
};

export async function getMcpTools(client: MCPClient): Promise<ToolSet> {
  const raw = (await client.tools()) as unknown as Record<string, RawMcpTool>;
  const tools: Record<string, unknown> = {};
  for (const [name, tool] of Object.entries(raw)) {
    const execute = tool.execute;
    tools[name] = {
      description: tool.description,
      inputSchema: tool.inputSchema,
      // eslint-disable-next-line @typescript-eslint/no-explicit-any
      execute: async (input: unknown, options?: any) => {
        if (!execute) throw new Error(`MCP tool ${name} has no execute function`);
        // Keep only the decision-complete fields (see lib/compact.ts) so every step stays token-light.
        return compactToolResult(name, unwrapToolResult(await execute(input, options)));
      },
    };
  }
  return tools as ToolSet;
}
