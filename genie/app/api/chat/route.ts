// Genie chat endpoint: Vercel AI SDK streamText + Groq + the Twiggy remote MCP server.
//
// One request = one user turn. The MCP client uses the user's bearer token from the httpOnly cookie,
// so the model never sees or chooses an identity. Tool results stream to the browser as UIMessage
// parts (the tool trace); the step loop keeps going until the model stops calling tools.
import { createGroq } from '@ai-sdk/groq';
import {
  convertToModelMessages,
  createUIMessageStreamResponse,
  stepCountIs,
  streamText,
  toUIMessageStream,
  type UIMessage,
} from 'ai';
import { getProfile, getToken } from '@/lib/backend';
import { connectMcp, getMcpTools } from '@/lib/mcp';
import { profileContext } from '@/lib/profile';
import { SYSTEM_PROMPT } from '@/lib/system-prompt';

export const runtime = 'nodejs';
export const maxDuration = 120;
export const dynamic = 'force-dynamic';

const DEFAULT_MODEL = 'openai/gpt-oss-120b';
const MAX_STEPS = 10;

function jsonError(message: string, status: number) {
  return Response.json({ error: message }, { status });
}

export async function POST(req: Request) {
  const token = await getToken();
  if (!token) return jsonError('You are not signed in. Please sign in again.', 401);

  const apiKey = process.env.GROQ_API_KEY;
  if (!apiKey) {
    return jsonError(
      'GROQ_API_KEY is not configured on the server. Add it to genie/.env.local (or the Vercel project env vars) and restart.',
      503,
    );
  }

  let body: { messages?: UIMessage[] };
  try {
    body = (await req.json()) as { messages?: UIMessage[] };
  } catch {
    return jsonError('Invalid JSON body.', 400);
  }
  const incoming = Array.isArray(body.messages) ? body.messages : [];
  if (incoming.length === 0) return jsonError('No messages to send.', 400);
  // Keep the context bounded: the last 40 UIMessages are plenty for one shopping conversation.
  const history = incoming.slice(-40);

  let mcpClient;
  try {
    mcpClient = await connectMcp(token);
  } catch (error) {
    console.error('[genie] MCP connect failed', error);
    return jsonError(
      `Could not connect to the Twiggy MCP server (${error instanceof Error ? error.message : String(error)}). Check TWIGGY_API_URL and that the backend is up.`,
      502,
    );
  }

  try {
    const profile = await getProfile(token);
    const tools = await getMcpTools(mcpClient);
    // GROQ_BASE_URL is optional (OpenAI-compatible proxy or a local test double); unset means Groq's API.
    const groq = createGroq({ apiKey, baseURL: process.env.GROQ_BASE_URL || undefined });
    const model = groq(process.env.GROQ_MODEL || DEFAULT_MODEL);

    // Give the model the saved profile up front (saves a get_my_profile round-trip every intent) without
    // touching the static system prompt, so the system prompt + tool schemas stay cacheable across steps.
    const modelMessages = await convertToModelMessages(history);
    if (profile) {
      const note = profileContext(profile);
      const firstUser = modelMessages.find((m) => m.role === 'user');
      if (firstUser) {
        if (typeof firstUser.content === 'string') {
          firstUser.content = `${note}\n\n${firstUser.content}`;
        } else if (Array.isArray(firstUser.content)) {
          const textPart = firstUser.content.find((p) => p.type === 'text') as { type: 'text'; text: string } | undefined;
          if (textPart) {
            textPart.text = `${note}\n\n${textPart.text}`;
          } else {
            firstUser.content = [{ type: 'text', text: note }, ...firstUser.content];
          }
        }
      }
    }

    // Genie uses the canonical system prompt shared with evals/run.py (lib/system-prompt.ts, generated
    // from evals/prompts/genie_system_prompt.txt). The MCP server's `instructions` field repeats the same
    // tool rules for third-party MCP clients; it is intentionally NOT appended here to save ~500 tokens per step.
    const result = streamText({
      model,
      instructions: SYSTEM_PROMPT,
      messages: modelMessages,
      tools,
      stopWhen: stepCountIs(MAX_STEPS),
      temperature: 0.2,
      onStepFinish: (step) => {
        const calls = (step.toolCalls ?? []).map((c) => (c as { toolName?: string }).toolName ?? 'tool');
        console.log(`[genie] step ${step.stepNumber} finish=${step.finishReason} tools=[${calls.join(', ')}]`);
      },
      onError: ({ error }) => {
        console.error('[genie] streamText error:', error);
      },
    });

    const uiStream = toUIMessageStream({
      stream: result.stream,
      onError: (error) => {
        console.error('[genie] UI stream error:', error);
        const message = error instanceof Error ? error.message : String(error);
        return `The model call failed: ${message.slice(0, 300)}`;
      },
      onEnd: () => {
        void mcpClient.close().catch(() => {});
      },
    });

    return createUIMessageStreamResponse({ stream: uiStream });
  } catch (error) {
    void mcpClient.close().catch(() => {});
    console.error('[genie] chat handler failed', error);
    return jsonError(`Genie could not start the conversation: ${error instanceof Error ? error.message : String(error)}`, 500);
  }
}
