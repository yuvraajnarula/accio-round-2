// Helpers for reading AI SDK UIMessage parts that carry tool calls/results.
// The MCP toolset is dynamic, so parts can arrive either as `dynamic-tool` (with toolName)
// or as `tool-<name>` depending on how the stream was produced.
import type { ToolInfo } from '@/lib/types';

export function partToolInfo(part: unknown): ToolInfo | null {
  if (!part || typeof part !== 'object') return null;
  const p = part as Record<string, unknown>;
  const type = typeof p.type === 'string' ? p.type : '';

  const base = {
    toolCallId: typeof p.toolCallId === 'string' ? p.toolCallId : undefined,
    state: typeof p.state === 'string' ? p.state : undefined,
    input: p.input,
    output: p.output,
    errorText: typeof p.errorText === 'string' ? p.errorText : undefined,
  };

  if (type === 'dynamic-tool' || type === 'dynamic_tool') {
    const name =
      (typeof p.toolName === 'string' && p.toolName) || (typeof p.name === 'string' && p.name) || 'tool';
    return { ...base, toolName: name };
  }
  if (type.startsWith('tool-')) {
    return { ...base, toolName: type.slice(5) };
  }
  return null;
}
