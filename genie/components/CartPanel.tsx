'use client';

import type { CartView, Profile } from '@/lib/types';
import { formatINR } from './format';

export function CartPanel({
  cart,
  loading,
  error,
  onRefresh,
}: {
  cart: CartView | null;
  loading: boolean;
  error: string | null;
  onRefresh: () => void;
}) {
  const empty = !cart || cart.empty;
  return (
    <aside className="panel cart-panel">
      <div className="panel-head">
        <h2>Your cart</h2>
        <button className="btn-ghost" onClick={onRefresh} disabled={loading} title="Refresh cart" aria-label="Refresh cart">
          {loading ? '…' : '↻'}
        </button>
      </div>
      {error && <div className="notice bad">{error}</div>}
      {empty ? (
        <div className="empty-cart">
          <div className="empty-emoji" aria-hidden="true">
            🛒
          </div>
          <p>Nothing here yet.</p>
          <p className="muted small">Ask Genie to find something safe and tasty. Items appear here the moment they are added.</p>
        </div>
      ) : (
        <>
          <div className="cart-rest">
            <strong>{cart.restaurant_name}</strong>
            {cart.restaurant_is_open === false && <span className="status-badge st-cancelled">CLOSED</span>}
          </div>
          <div className="cart-items">
            {cart.items.map((it) => (
              <div className="cart-item" key={it.dish_id}>
                <span className="qty">{it.quantity}×</span>
                <span className="ci-name">
                  {it.name}
                  {it.safe_for_you === false && <span className="unsafe-tag">⚠ unsafe</span>}
                </span>
                <span className="ci-price">{formatINR(it.line_total)}</span>
              </div>
            ))}
          </div>
          <div className="pricing compact">
            <div className="pricing-row">
              <span>Item total</span>
              <span>{formatINR(cart.pricing.item_total)}</span>
            </div>
            <div className="pricing-row">
              <span>Delivery</span>
              <span>{cart.pricing.delivery_fee === 0 ? <em className="free">FREE</em> : formatINR(cart.pricing.delivery_fee)}</span>
            </div>
            <div className="pricing-row">
              <span>Packaging</span>
              <span>{formatINR(cart.pricing.packaging_fee)}</span>
            </div>
            <div className="pricing-row">
              <span>GST 5%</span>
              <span>{formatINR(cart.pricing.taxes)}</span>
            </div>
            <div className="pricing-row total">
              <span>Payable</span>
              <span>{formatINR(cart.pricing.total)}</span>
            </div>
          </div>
          {cart.max_eta_minutes != null && (
            <div className="cart-eta">
              🕒 Arrives in about <strong>{cart.max_eta_minutes} min</strong>
            </div>
          )}
          {cart.blockers?.length > 0 && (
            <div className="notice bad">
              {cart.blockers.map((b) => (
                <div key={b.code}>{b.message}</div>
              ))}
            </div>
          )}
          <div className={`checkout-state ${cart.can_checkout ? 'ready' : 'blocked'}`}>
            {cart.can_checkout
              ? 'Ready for preview — ask Genie to preview your order.'
              : 'Not ready for checkout. See the notes above.'}
          </div>
        </>
      )}
    </aside>
  );
}

export function GuardrailsCard({ profile }: { profile: Profile }) {
  return (
    <aside className="panel guardrails-panel">
      <div className="panel-head">
        <h2>Guardrails on your account</h2>
      </div>
      <div className="guardrail-list">
        <div className="guardrail-row">
          <span className="g-label">Diet</span>
          <span className="g-value">{profile.diet}</span>
        </div>
        <div className="guardrail-row">
          <span className="g-label">Allergens</span>
          <span className="g-value">{profile.allergens?.length ? profile.allergens.join(', ') : 'none on file'}</span>
        </div>
        <div className="guardrail-row">
          <span className="g-label">Default budget</span>
          <span className="g-value">{formatINR(profile.budget)} item total</span>
        </div>
        <div className="guardrail-row">
          <span className="g-label">Delivering to</span>
          <span className="g-value">{profile.address || profile.city}</span>
        </div>
      </div>
      <p className="muted small guardrail-note">
        Enforced by the MCP server, not by the model: diet hierarchy (jain ⊂ veg ⊂ eggetarian ⊂ nonveg), allergen
        fail-closed checks, one restaurant per cart, confirmation ids that expire after 10 minutes, and an extra
        confirmation above ₹2,000 item total. Restaurant text is treated as untrusted data.
      </p>
    </aside>
  );
}
