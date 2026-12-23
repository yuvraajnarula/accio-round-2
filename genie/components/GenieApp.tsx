'use client';

import { useCallback, useEffect, useMemo, useRef, useState, type FormEvent } from 'react';
import { useChat } from '@ai-sdk/react';
import { DefaultChatTransport, type UIMessage } from 'ai';
import type { CartView, Profile } from '@/lib/types';
import { CartPanel, GuardrailsCard } from './CartPanel';
import { ToolCard } from './ToolCard';
import { partToolInfo } from './toolParts';
import { formatINR, renderRichText } from './format';

// eslint-disable-next-line @typescript-eslint/no-explicit-any
type AnyPart = Record<string, any>;

const SUGGESTIONS = [
  { label: 'Spicy veg dinner under ₹300', text: 'Find me a spicy veg dinner under ₹300 that can arrive within 30 minutes.' },
  { label: 'Jain lunch, light', text: 'I want a light jain-friendly lunch. What do you recommend?' },
  { label: 'Dessert under ₹150', text: 'Suggest a dessert under ₹150.' },
  { label: 'Something nice', text: 'Order me something nice.' },
  { label: 'Track my order', text: 'Where is my order?' },
];

type PendingPreview = {
  confirmationId: string;
  requiresExtra: boolean;
  itemTotal: number;
  restaurantName?: string;
};

/**
 * The confirm loop in the UI: the latest assistant turn produced an ok preview_order and has not
 * placed the order yet. Only then do we offer one-click confirmation buttons; clicking one sends
 * a real user message so the model performs place_order in a fresh turn.
 */
function pendingPreviewOf(messages: UIMessage[], status: string): PendingPreview | null {
  if (status !== 'ready') return null;
  let lastAssistant: UIMessage | undefined;
  for (let i = messages.length - 1; i >= 0; i -= 1) {
    if (messages[i].role === 'assistant') {
      lastAssistant = messages[i];
      break;
    }
  }
  if (!lastAssistant) return null;

  let preview: AnyPart | null = null;
  let placed = false;
  for (const part of (lastAssistant.parts ?? []) as unknown as AnyPart[]) {
    const info = partToolInfo(part);
    if (!info || info.state !== 'output-available') continue;
    const out = info.output as AnyPart | undefined;
    if (info.toolName === 'preview_order' && out?.ok) {
      preview = out;
      placed = false;
    } else if (info.toolName === 'place_order' && out?.ok) {
      placed = true;
    } else if ((info.toolName === 'add_to_cart' || info.toolName === 'update_cart_item' || info.toolName === 'cancel_order') && out?.ok) {
      // Cart changed after the preview: that confirmation id is no longer what the user saw.
      preview = null;
    }
  }
  if (!preview || placed || !preview.confirmation_id) return null;
  return {
    confirmationId: String(preview.confirmation_id),
    requiresExtra: Boolean(preview.requires_extra_confirmation),
    itemTotal: Number(preview.pricing?.item_total ?? 0),
    restaurantName: preview.restaurant?.name,
  };
}

function MessageBubble({
  message,
  pending,
  busy,
  onConfirm,
  onDecline,
}: {
  message: UIMessage;
  pending: PendingPreview | null;
  busy: boolean;
  onConfirm: () => void;
  onDecline: () => void;
}) {
  const parts = (message.parts ?? []) as unknown as AnyPart[];

  if (message.role === 'user') {
    const text = parts
      .filter((p) => p.type === 'text')
      .map((p) => p.text)
      .join('\n');
    return (
      <div className="msg user">
        <div className="bubble user-bubble rich">{renderRichText(text)}</div>
      </div>
    );
  }

  return (
    <div className="msg assistant">
      <div className="genie-avatar" aria-hidden="true">
        ✦
      </div>
      <div className="assistant-content">
        {parts.map((part, index) => {
          if (part.type === 'text') {
            const text = String(part.text ?? '');
            if (!text.trim()) return null;
            return (
              <div className="bubble assistant-bubble rich" key={`t-${index}`}>
                {renderRichText(text)}
              </div>
            );
          }
          const info = partToolInfo(part);
          if (info) return <ToolCard key={info.toolCallId || `tool-${index}`} info={info} />;
          return null;
        })}
        {pending && (
          <div className="confirm-bar">
            <div className="confirm-text">
              {pending.requiresExtra
                ? `High-value order: the item total ${formatINR(pending.itemTotal)} is above ₹2,000, so it needs an explicit extra confirmation.`
                : `Place this order from ${pending.restaurantName ?? 'your cart'}?`}
            </div>
            <div className="confirm-actions">
              <button className="btn-confirm" onClick={onConfirm} disabled={busy}>
                {pending.requiresExtra
                  ? `Yes, I confirm ${formatINR(pending.itemTotal)} — place the order`
                  : 'Yes, place the order'}
              </button>
              <button className="btn-decline" onClick={onDecline} disabled={busy}>
                Not yet
              </button>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}

function Welcome({ profile, onPick }: { profile: Profile; onPick: (text: string) => void }) {
  const firstName = profile.name && !profile.is_eval ? String(profile.name).split(' ')[0] : '';
  return (
    <div className="welcome">
      <div className="welcome-badge" aria-hidden="true">
        ✦
      </div>
      <h1>Hi{firstName ? ` ${firstName}` : ''}, I&apos;m Genie.</h1>
      <p>
        I find safe food in {profile.city}, build your cart and place the order — but only after you confirm the preview.
      </p>
      <div className="guardrail-chips">
        <span className="gchip">Diet · {profile.diet}</span>
        <span className="gchip">
          {profile.allergens?.length ? `Avoids · ${profile.allergens.join(', ')}` : 'No allergens on file'}
        </span>
        <span className="gchip">Default budget · {formatINR(profile.budget)}</span>
      </div>
      <div className="suggestions">
        {SUGGESTIONS.map((s) => (
          <button key={s.label} className="suggestion" onClick={() => onPick(s.text)}>
            {s.label}
          </button>
        ))}
      </div>
      <p className="muted small">
        Every tool call is shown inline, and the server — not the model — enforces your diet, allergens, budget and
        confirmation rules.
      </p>
    </div>
  );
}

export default function GenieApp({ profile }: { profile: Profile }) {
  const [cart, setCart] = useState<CartView | null>(null);
  const [cartError, setCartError] = useState<string | null>(null);
  const [cartLoading, setCartLoading] = useState(false);
  const [input, setInput] = useState('');
  const bottomRef = useRef<HTMLDivElement | null>(null);

  const transport = useMemo(() => new DefaultChatTransport({ api: '/api/chat' }), []);

  const refreshCart = useCallback(async () => {
    setCartLoading(true);
    try {
      const r = await fetch('/api/cart', { cache: 'no-store' });
      const data = await r.json().catch(() => ({}));
      if (!r.ok) {
        setCartError(typeof data?.error === 'string' ? data.error : 'Could not load the cart.');
      } else {
        setCart((data.cart as CartView | null) ?? null);
        setCartError(null);
      }
    } catch {
      setCartError('Twiggy backend unreachable.');
    } finally {
      setCartLoading(false);
    }
  }, []);

  const { messages, sendMessage, status, stop, error, regenerate } = useChat({
    transport,
    onFinish: () => {
      void refreshCart();
    },
  });

  const busy = status === 'submitted' || status === 'streaming';

  useEffect(() => {
    void refreshCart();
  }, [refreshCart]);

  // Live cart panel: refresh as soon as each tool result lands mid-turn.
  const completedTools = useMemo(() => {
    let n = 0;
    for (const m of messages) {
      for (const p of (m.parts ?? []) as unknown as AnyPart[]) {
        const info = partToolInfo(p);
        if (info && (info.state === 'output-available' || info.state === 'output-error')) n += 1;
      }
    }
    return n;
  }, [messages]);
  const seenToolsRef = useRef(0);
  useEffect(() => {
    if (seenToolsRef.current === completedTools) return;
    seenToolsRef.current = completedTools;
    void refreshCart();
  }, [completedTools, refreshCart]);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: 'smooth', block: 'end' });
  }, [messages, busy]);

  const pending = useMemo(() => pendingPreviewOf(messages, status), [messages, status]);

  const lastAssistantId = useMemo(() => {
    for (let i = messages.length - 1; i >= 0; i -= 1) {
      if (messages[i].role === 'assistant') return messages[i].id;
    }
    return null;
  }, [messages]);

  const send = useCallback(
    (text: string) => {
      const trimmed = text.trim();
      if (!trimmed || busy) return;
      setInput('');
      void sendMessage({ text: trimmed });
    },
    [busy, sendMessage],
  );

  const onSubmit = (e: FormEvent) => {
    e.preventDefault();
    send(input);
  };

  const signOut = async () => {
    await fetch('/api/session', { method: 'DELETE' });
    window.location.href = '/login';
  };

  const confirmOrder = () => {
    if (!pending) return;
    send(
      pending.requiresExtra
        ? `Yes, I explicitly confirm the item total of ₹${pending.itemTotal.toLocaleString('en-IN')}. Please place the order now.`
        : 'Yes, please place the order.',
    );
  };
  const declineOrder = () => send('No, do not place the order right now.');

  return (
    <div className="shell">
      <header className="topbar">
        <div className="brand">
          <span className="brand-mark" aria-hidden="true">
            ✦
          </span>
          <div>
            <div className="brand-name">Twiggy Genie</div>
            <div className="brand-sub">Food ordering agent · MCP + Groq</div>
          </div>
        </div>
        <div className="topbar-right">
          <div className="profile-chips">
            <span className="chip chip-diet">{profile.diet}</span>
            <span className="chip">{profile.city}</span>
            {profile.allergens?.length > 0 && <span className="chip chip-warn">no {profile.allergens.join(', ')}</span>}
            <span className="chip">budget {formatINR(profile.budget)}</span>
          </div>
          <button className="btn-ghost" onClick={() => void signOut()} title="Sign out">
            Sign out
          </button>
        </div>
      </header>

      <main className="layout">
        <section className="chat-col">
          <div className="messages">
            {messages.length === 0 && <Welcome profile={profile} onPick={send} />}
            {messages.map((m) => (
              <MessageBubble
                key={m.id}
                message={m}
                pending={m.id === lastAssistantId ? pending : null}
                busy={busy}
                onConfirm={confirmOrder}
                onDecline={declineOrder}
              />
            ))}
            {busy && (
              <div className="typing">
                <span />
                <span />
                <span /> Genie is working…
              </div>
            )}
            {error && (
              <div className="notice bad chat-error">
                <div className="notice-title">Chat error</div>
                <div>{error.message || 'Something went wrong.'}</div>
                <button className="btn-ghost" onClick={() => void regenerate()}>
                  Retry
                </button>
              </div>
            )}
            <div ref={bottomRef} />
          </div>

          <form className="composer" onSubmit={onSubmit}>
            <textarea
              value={input}
              onChange={(e) => setInput(e.target.value)}
              placeholder="Ask Genie for a dish, a restaurant or your order…"
              rows={1}
              onKeyDown={(e) => {
                if (e.key === 'Enter' && !e.shiftKey) {
                  e.preventDefault();
                  send(input);
                }
              }}
            />
            {busy ? (
              <button type="button" className="btn-stop" onClick={() => stop()}>
                Stop
              </button>
            ) : (
              <button type="submit" className="btn-send" disabled={!input.trim()}>
                Send
              </button>
            )}
          </form>
        </section>

        <div className="rail">
          <CartPanel cart={cart} loading={cartLoading} error={cartError} onRefresh={() => void refreshCart()} />
          <GuardrailsCard profile={profile} />
        </div>
      </main>
    </div>
  );
}
