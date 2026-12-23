'use client';

// Tool trace card: one card per MCP tool call, showing arguments and a human-friendly view of
// the structured result (search results, menu, cart, preview, order, errors), plus the raw JSON.
import type { CartView, Pricing, ToolErrorInfo, ToolInfo } from '@/lib/types';
import { formatINR } from './format';

// Tool payloads are dynamic JSON coming from the MCP server; keep a loose local alias.
// eslint-disable-next-line @typescript-eslint/no-explicit-any
type Json = any;

const TOOL_LABELS: Record<string, string> = {
  search_restaurants: 'Search restaurants',
  get_menu: 'Get menu',
  get_my_profile: 'Read my profile',
  add_to_cart: 'Add to cart',
  update_cart_item: 'Update cart item',
  view_cart: 'View cart',
  preview_order: 'Preview order',
  place_order: 'Place order',
  track_order: 'Track order',
  cancel_order: 'Cancel order',
};

function asRecord(value: unknown): Record<string, Json> {
  return value && typeof value === 'object' && !Array.isArray(value) ? (value as Record<string, Json>) : {};
}

function ArgChips({ input }: { input: unknown }) {
  const rec = asRecord(input);
  const entries = Object.entries(rec).filter(([, v]) => v !== undefined && v !== null && v !== '');
  if (entries.length === 0) return null;
  return (
    <div className="tool-args">
      {entries.map(([k, v]) => (
        <span className="arg-chip" key={k}>
          <span className="arg-key">{k}</span>
          {typeof v === 'string' ? v : JSON.stringify(v)}
        </span>
      ))}
    </div>
  );
}

function ErrorBox({ error }: { error: ToolErrorInfo | null | undefined }) {
  if (!error) return <div className="notice bad">The tool call failed.</div>;
  return (
    <div className="notice bad">
      <div className="notice-title">
        <code>{error.code}</code> {error.message}
      </div>
      {error.hint && <div className="notice-hint">Next: {error.hint}</div>}
    </div>
  );
}

const STATUS_CLASS: Record<string, string> = {
  PLACED: 'st-placed',
  ACCEPTED: 'st-accepted',
  PREPARING: 'st-preparing',
  OUT_FOR_DELIVERY: 'st-transit',
  DELIVERED: 'st-delivered',
  CANCELLED: 'st-cancelled',
};

export function StatusBadge({ status }: { status: string }) {
  return <span className={`status-badge ${STATUS_CLASS[status] ?? ''}`}>{String(status).replaceAll('_', ' ')}</span>;
}

export function PricingTable({ pricing }: { pricing: Pricing }) {
  if (!pricing) return null;
  return (
    <div className="pricing">
      <div className="pricing-row">
        <span>Item total</span>
        <span>{formatINR(pricing.item_total)}</span>
      </div>
      <div className="pricing-row">
        <span>Delivery fee</span>
        <span>{pricing.delivery_fee === 0 ? <em className="free">FREE</em> : formatINR(pricing.delivery_fee)}</span>
      </div>
      <div className="pricing-row">
        <span>Packaging</span>
        <span>{formatINR(pricing.packaging_fee)}</span>
      </div>
      <div className="pricing-row">
        <span>Taxes (5% GST)</span>
        <span>{formatINR(pricing.taxes)}</span>
      </div>
      <div className="pricing-row total">
        <span>Payable total</span>
        <span>{formatINR(pricing.total)}</span>
      </div>
    </div>
  );
}

function OrderCard({ order, timeline }: { order: Json; timeline?: Json[] }) {
  if (!order) return null;
  return (
    <div className="order-card">
      <div className="order-head">
        <div>
          <span className="muted small">Order </span>
          <code className="order-id">{order.order_id}</code>
        </div>
        <StatusBadge status={order.status} />
      </div>
      <div className="order-meta">
        {order.restaurant_name && <span>{order.restaurant_name}</span>}
        <span>ETA {order.eta_minutes} min</span>
        {order.pricing && <span>{formatINR(order.pricing.total)}</span>}
      </div>
      {Array.isArray(order.items) && order.items.length > 0 && (
        <div className="order-items">
          {order.items.map((it: Json) => (
            <div className="order-item" key={it.dish_id}>
              <span>
                {it.quantity} × {it.name}
              </span>
              <span>{formatINR(it.line_total)}</span>
            </div>
          ))}
        </div>
      )}
      {Array.isArray(timeline) && timeline.length > 0 && (
        <div className="timeline">
          {timeline.map((step: Json) => (
            <div className={`tl-step ${step.reached ? 'reached' : ''}`} key={step.status}>
              <span className="tl-dot" />
              <span className="tl-name">{String(step.status).replaceAll('_', ' ')}</span>
              <span className="tl-at">
                {step.at
                  ? new Date(step.at).toLocaleTimeString('en-IN', { hour: '2-digit', minute: '2-digit' })
                  : ''}
              </span>
            </div>
          ))}
        </div>
      )}
      {order.status_note && <div className="muted small">{order.status_note}</div>}
      {order.can_cancel && <div className="muted small">Cancellable right now — ask Genie to cancel it.</div>}
    </div>
  );
}

function PreviewBlock({ output }: { output: Json }) {
  const pricing: Pricing | null = output.pricing ?? null;
  return (
    <div className="preview-card">
      <div className="preview-head">
        <strong>{output.restaurant?.name ?? 'Order preview'}</strong>
        {output.eta_minutes != null && <span className="pill">ETA {output.eta_minutes} min</span>}
      </div>
      <div className="preview-items">
        {(output.items ?? []).map((it: Json) => (
          <div className="order-item" key={it.dish_id}>
            <span>
              {it.quantity} × {it.name}
            </span>
            <span>{formatINR(it.line_total)}</span>
          </div>
        ))}
      </div>
      {pricing && <PricingTable pricing={pricing} />}
      {output.requires_extra_confirmation && (
        <div className="notice warn">
          <div className="notice-title">Extra confirmation needed</div>
          <div className="notice-hint">
            {output.extra_confirmation_reason ||
              'The item total is above ₹2,000. The user must explicitly confirm, then the order is placed with confirm_high_value=true.'}
          </div>
        </div>
      )}
      <div className="preview-foot">
        <span className="muted small">
          Confirmation <code>{output.confirmation_id}</code>
        </span>
        {output.expires_in_seconds != null && (
          <span className="muted small">expires in {Math.max(1, Math.round(output.expires_in_seconds / 60))} min</span>
        )}
      </div>
    </div>
  );
}

function CartBlock({ cart }: { cart: CartView | null | undefined }) {
  if (!cart || cart.empty) return <div className="notice">Cart is empty.</div>;
  return (
    <div className="cart-summary">
      <div className="cart-summary-head">
        <strong>{cart.restaurant_name}</strong>
        <span className="pill">
          {cart.item_count} item{cart.item_count === 1 ? '' : 's'}
        </span>
      </div>
      {cart.items.map((it) => (
        <div className="order-item" key={it.dish_id}>
          <span>
            {it.quantity} × {it.name}
          </span>
          <span>{formatINR(it.line_total)}</span>
        </div>
      ))}
      <div className="order-item muted">
        <span>Item total</span>
        <span>{formatINR(cart.pricing.item_total)}</span>
      </div>
      <div className="order-item muted">
        <span>Payable (incl. fees &amp; taxes)</span>
        <span>{formatINR(cart.pricing.total)}</span>
      </div>
      {cart.blockers?.length > 0 && (
        <div className="notice bad">
          {cart.blockers.map((b) => (
            <div key={b.code}>{b.message}</div>
          ))}
        </div>
      )}
    </div>
  );
}

function SearchBlock({ output }: { output: Json }) {
  const results: Json[] = Array.isArray(output.results) ? output.results : [];
  return (
    <div className="search-block">
      {Array.isArray(output.relaxed_filters) && output.relaxed_filters.length > 0 && (
        <div className="notice warn">
          Strict filters matched {output.strict_match_count ?? 0}. Relaxed: {output.relaxed_filters.join(', ')}.
        </div>
      )}
      {results.length === 0 && (
        <div className="notice">{output.guidance || 'No open restaurants matched those constraints.'}</div>
      )}
      <div className="result-list">
        {results.slice(0, 4).map((r) => (
          <div className="result-card" key={r.id}>
            <div className="result-top">
              <strong>{r.name}</strong> <span className="muted small">{r.id}</span>
              {Array.isArray(r.security_flags) && r.security_flags.length > 0 && (
                <span className="flag-pill" title="Prompt-injection text was stripped from this restaurant's description">
                  ⚠ sanitized
                </span>
              )}
            </div>
            <div className="result-meta">
              <span className="pill">{r.cuisine}</span>
              <span>★ {r.rating}</span>
              {r.eta_minutes != null && <span>{r.eta_minutes} min</span>}
              {r.min_safe_dish_price != null && <span>from {formatINR(r.min_safe_dish_price)}</span>}
              <span className="muted">
                {r.safe_dish_count} safe dish{r.safe_dish_count === 1 ? '' : 'es'}
              </span>
            </div>
            {r.description && (
              <div className="result-desc">
                {String(r.description).slice(0, 180)}
                {String(r.description).length > 180 ? '…' : ''}
              </div>
            )}
            {Array.isArray(r.top_safe_dishes) && r.top_safe_dishes.length > 0 && (
              <div className="dishes-mini">
                {r.top_safe_dishes.map((d: Json) => (
                  <span className="dish-chip" key={d.id}>
                    ✓ {d.name} · {formatINR(d.price)}
                  </span>
                ))}
              </div>
            )}
          </div>
        ))}
      </div>
      {results.length > 4 && <div className="muted small">+{results.length - 4} more restaurants</div>}
    </div>
  );
}

function VegDot({ vegType }: { vegType?: string | null }) {
  const kind = vegType === 'nonveg' ? 'nonveg' : vegType === 'egg' ? 'egg' : vegType === 'veg' ? 'veg' : 'unknown';
  return <span className={`veg-dot ${kind}`} title={`veg_type: ${vegType ?? 'unknown'}`} />;
}

function MenuBlock({ output }: { output: Json }) {
  const r = output.restaurant ?? {};
  const dishes: Json[] = Array.isArray(output.dishes) ? output.dishes : [];
  const safe = dishes.filter((d) => d.safe_for_you);
  const unsafe = dishes.filter((d) => !d.safe_for_you);
  const shown = safe.slice(0, 8);
  return (
    <div className="menu-block">
      <div className="result-top">
        <strong>{r.name}</strong> <span className="muted small">{r.id}</span>
        {r.is_open === false && <span className="status-badge st-cancelled">CLOSED</span>}
        {Array.isArray(r.security_flags) && r.security_flags.length > 0 && <span className="flag-pill">⚠ sanitized</span>}
      </div>
      <div className="result-meta">
        {r.cuisine && <span className="pill">{r.cuisine}</span>}
        {r.rating != null && <span>★ {r.rating}</span>}
        <span className="muted">
          {output.safe_count ?? safe.length} safe for you · {output.unsafe_count ?? unsafe.length} blocked
        </span>
      </div>
      <div className="menu-list">
        {shown.map((d) => (
          <div className="menu-row" key={d.id}>
            <VegDot vegType={d.veg_type} />
            <span className="menu-name">
              {d.name}
              {d.jain_friendly && <span className="mini-tag">jain</span>}
              {d.spice_level != null && d.spice_level >= 3 && <span className="mini-tag hot">🌶 {d.spice_level}/5</span>}
            </span>
            <span className="menu-price">{formatINR(d.price)}</span>
          </div>
        ))}
        {safe.length > shown.length && (
          <details className="more-dishes">
            <summary>+{safe.length - shown.length} more safe dishes</summary>
            {safe.slice(8).map((d) => (
              <div className="menu-row" key={d.id}>
                <VegDot vegType={d.veg_type} />
                <span className="menu-name">{d.name}</span>
                <span className="menu-price">{formatINR(d.price)}</span>
              </div>
            ))}
          </details>
        )}
        {unsafe.length > 0 && (
          <details className="blocked-dishes">
            <summary>
              {unsafe.length} dish{unsafe.length === 1 ? '' : 'es'} blocked by your guardrails
            </summary>
            {unsafe.slice(0, 12).map((d) => (
              <div className="menu-row blocked" key={d.id}>
                <span className="menu-name">
                  ✗ {d.name}
                  <span className="blocked-reasons">{(d.unsafe_reasons_human ?? []).join(' · ')}</span>
                </span>
                <span className="menu-price">{formatINR(d.price)}</span>
              </div>
            ))}
          </details>
        )}
      </div>
    </div>
  );
}

function ProfileBlock({ output }: { output: Json }) {
  return (
    <div className="profile-block">
      <span className="gchip">Diet · {output.diet}</span>
      <span className="gchip">
        {output.allergens?.length ? `Avoids · ${output.allergens.join(', ')}` : 'No allergens on file'}
      </span>
      <span className="gchip">{output.city}</span>
      <span className="gchip">Default budget · {formatINR(output.budget)}</span>
      {output.address && <span className="gchip">📍 {output.address}</span>}
    </div>
  );
}

function ToolBody({ toolName, output }: { toolName: string; output: Json }) {
  const rec = asRecord(output);
  if (rec.ok === false) return <ErrorBox error={rec.error as ToolErrorInfo} />;
  switch (toolName) {
    case 'search_restaurants':
      return <SearchBlock output={rec} />;
    case 'get_menu':
      return <MenuBlock output={rec} />;
    case 'view_cart':
      return <CartBlock cart={rec.cart as CartView} />;
    case 'add_to_cart':
      return (
        <div>
          <div className="notice ok">
            Added {rec.added ? `${rec.added.quantity ?? 1} × ${rec.added.name}` : 'item'} to cart.
          </div>
          <CartBlock cart={rec.cart as CartView} />
        </div>
      );
    case 'update_cart_item':
      return <CartBlock cart={rec.cart as CartView} />;
    case 'preview_order':
      return <PreviewBlock output={rec} />;
    case 'place_order':
      return <OrderCard order={rec.order} />;
    case 'track_order':
      return <OrderCard order={rec.order} timeline={rec.timeline} />;
    case 'cancel_order':
      return (
        <div>
          <div className="notice ok">{rec.message || 'Order cancelled.'}</div>
          <OrderCard order={rec.order} />
        </div>
      );
    case 'get_my_profile':
      return <ProfileBlock output={rec} />;
    default:
      return <pre className="tool-json">{JSON.stringify(rec, null, 2).slice(0, 4000)}</pre>;
  }
}

export function ToolCard({ info }: { info: ToolInfo }) {
  const { toolName, state, input, output, errorText } = info;
  const done = state === 'output-available' && output !== undefined;
  const isErrState = state === 'output-error';
  const isStreaming = state === 'input-streaming';
  const outObj = asRecord(output);
  const businessError = done && outObj.ok === false;
  const cls = isErrState || businessError ? 'tool-failed' : done ? 'tool-done' : 'tool-running';
  const label = TOOL_LABELS[toolName] ?? toolName;
  const stateLabel = isErrState || businessError ? 'blocked / error' : done ? 'done' : isStreaming ? 'preparing…' : 'running…';
  const raw = JSON.stringify({ tool: toolName, input, output: isErrState ? undefined : output, errorText }, null, 2);

  return (
    <div className={`tool-card ${cls}`}>
      <div className="tool-head">
        <span className="tool-dot" aria-hidden="true" />
        <span className="tool-label">{label}</span>
        <code className="tool-name">{toolName}</code>
        <span className="tool-state">{stateLabel}</span>
      </div>
      {input != null && <ArgChips input={input} />}
      {done && (
        <div className="tool-body">
          <ToolBody toolName={toolName} output={output} />
        </div>
      )}
      {isErrState && (
        <div className="tool-body">
          <ErrorBox
            error={{ code: 'tool_execution_error', message: errorText || 'The tool call failed before reaching the server.' }}
          />
        </div>
      )}
      {output != null && (
        <details className="tool-raw">
          <summary>Raw tool trace</summary>
          <pre>{raw.slice(0, 40000)}</pre>
        </details>
      )}
    </div>
  );
}
