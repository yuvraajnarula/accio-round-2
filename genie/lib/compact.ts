// Compaction of Twiggy MCP tool results before they enter the model's context.
//
// MCP returns every result twice (content text + structuredContent); unwrapToolResult keeps one copy,
// and compactToolResult keeps only the fields the model needs to reason and reply. This trims the
// fixed token overhead of every step (menu payloads, repeated notices, free-text hints that duplicate
// error messages). Mirrors compact_tool_result() in evals/run.py - keep the two in sync.

type Json = Record<string, unknown>;

function isRecord(v: unknown): v is Json {
  return typeof v === 'object' && v !== null && !Array.isArray(v);
}

function rec(v: unknown): Json {
  return isRecord(v) ? v : {};
}

function arr(v: unknown): unknown[] {
  return Array.isArray(v) ? v : [];
}

function pickNonNil(source: Json, keys: readonly string[]): Json {
  const out: Json = {};
  for (const k of keys) {
    if (source[k] !== undefined && source[k] !== null) out[k] = source[k];
  }
  return out;
}

/** Python-style truthiness (empty arrays/objects/strings are false) so optional fields compact identically. */
function truthy(v: unknown): boolean {
  if (v === null || v === undefined || v === false || v === 0 || v === '') return false;
  if (Array.isArray(v)) return v.length > 0;
  if (isRecord(v)) return Object.keys(v).length > 0;
  return true;
}

function compactPricing(pricing: unknown): Json | undefined {
  if (!isRecord(pricing)) return undefined;
  const keys = Object.keys(pricing);
  if (keys.length === 0) return undefined;
  const out: Json = {};
  for (const k of ['item_total', 'delivery_fee', 'packaging_fee', 'taxes', 'total']) {
    if (k in pricing) out[k] = pricing[k];
  }
  return out;
}

function compactError(error: unknown): Json | undefined {
  if (!isRecord(error) || Object.keys(error).length === 0) return undefined;
  const out: Json = { code: error.code ?? null, message: error.message ?? null };
  if (truthy(error.hint)) out.hint = error.hint;
  return out;
}

function compactCartItem(item: unknown): Json {
  const it = rec(item);
  const row = pickNonNil(it, ['dish_id', 'name', 'quantity', 'unit_price', 'line_total', 'safe_for_you']);
  if (truthy(it.unsafe_reasons_human)) row.unsafe_reasons_human = it.unsafe_reasons_human;
  return row;
}

function compactCart(cart: unknown): Json | undefined {
  if (!isRecord(cart) || Object.keys(cart).length === 0) return undefined;
  if (cart.empty) return { empty: true, item_count: 0, item_total: 0, total: 0 };
  const out: Json = {
    empty: false,
    restaurant_id: cart.restaurant_id ?? null,
    restaurant_name: cart.restaurant_name ?? null,
    restaurant_is_open: cart.restaurant_is_open ?? null,
    items: arr(cart.items).map(compactCartItem),
    item_count: cart.item_count ?? null,
    pricing: compactPricing(cart.pricing) ?? null,
    max_eta_minutes: cart.max_eta_minutes ?? null,
    can_checkout: cart.can_checkout ?? null,
  };
  if (Array.isArray(cart.blockers) && cart.blockers.length > 0) {
    out.blockers = cart.blockers.map((b) => compactError(b) ?? {});
  }
  return out;
}

function compactDish(dish: unknown): Json {
  const d = rec(dish);
  const out = pickNonNil(d, ['id', 'name', 'price', 'veg_type', 'jain_friendly', 'spice_level', 'eta_minutes']);
  out.allergens = Array.isArray(d.allergens) ? d.allergens : [];
  out.safe_for_you = d.safe_for_you ?? null;
  if (truthy(d.unsafe_reasons_human)) out.unsafe_reasons_human = d.unsafe_reasons_human;
  else if (truthy(d.unsafe_reasons)) out.unsafe_reasons = d.unsafe_reasons;
  return out;
}

function compactRestaurant(restaurant: unknown, withDishes = true): Json {
  const r = rec(restaurant);
  const out = pickNonNil(r, [
    'id',
    'name',
    'cuisine',
    'rating',
    'eta_minutes',
    'min_safe_dish_price',
    'safe_dish_count',
    'is_open',
    'distance_km',
  ]);
  if (truthy(r.description)) out.description = r.description;
  if (truthy(r.security_flags)) out.security_flags = r.security_flags;
  if (withDishes) out.top_safe_dishes = arr(r.top_safe_dishes).map(compactDish);
  return out;
}

function compactOrder(order: unknown): Json {
  const o = rec(order);
  const out = pickNonNil(o, [
    'order_id',
    'status',
    'placed_at',
    'eta_minutes',
    'estimated_delivery_at',
    'restaurant_id',
    'restaurant_name',
    'delivery_address',
    'confirmation_id',
    'can_cancel',
    'elapsed_seconds',
    'status_note',
  ]);
  out.items = arr(o.items).map((it) => pickNonNil(rec(it), ['dish_id', 'name', 'quantity', 'unit_price', 'line_total']));
  out.pricing = compactPricing(o.pricing) ?? null;
  return out;
}

/**
 * Return the decision-complete, token-light view of a Twiggy tool result for the model.
 * Unknown tools fall through with their raw payload so new tools keep working.
 */
export function compactToolResult(name: string, result: unknown): unknown {
  if (!isRecord(result)) return { ok: true, result };
  const ok = result.ok === undefined ? true : Boolean(result.ok);
  const err = compactError(result.error);

  switch (name) {
    case 'search_restaurants': {
      const out: Json = {
        ok,
        relaxed_filters: Array.isArray(result.relaxed_filters) ? result.relaxed_filters : [],
        strict_match_count: result.strict_match_count ?? null,
      };
      if (err) out.error = err;
      out.results = arr(result.results).map((r) => compactRestaurant(r));
      if (truthy(result.guidance)) out.guidance = result.guidance;
      return out;
    }

    case 'get_menu': {
      const out: Json = { ok };
      if (err) out.error = err;
      if (truthy(result.restaurant)) out.restaurant = compactRestaurant(result.restaurant, false);
      out.dishes = arr(result.dishes).map(compactDish);
      out.safe_count = result.safe_count ?? null;
      out.unsafe_count = result.unsafe_count ?? null;
      if (truthy(result.filtered_out_by_price)) out.filtered_out_by_price = result.filtered_out_by_price;
      if (truthy(result.guidance)) out.guidance = result.guidance;
      return out;
    }

    case 'view_cart':
    case 'add_to_cart':
    case 'update_cart_item': {
      const out: Json = { ok };
      if (err) out.error = err;
      if (truthy(result.added)) out.added = result.added;
      if (result.cart !== undefined && result.cart !== null) {
        const cart = compactCart(result.cart);
        if (cart) out.cart = cart;
      }
      if (truthy(result.guidance) && !ok) out.guidance = result.guidance;
      return out;
    }

    case 'preview_order': {
      const out: Json = { ok };
      if (err) {
        out.error = err;
        if (truthy(result.blockers)) out.blockers = arr(result.blockers).map((b) => compactError(b) ?? {});
        return out;
      }
      const rest = rec(result.restaurant);
      out.confirmation_id = result.confirmation_id ?? null;
      out.expires_in_seconds = result.expires_in_seconds ?? null;
      out.restaurant = pickNonNil(rest, ['id', 'name', 'is_open']);
      out.items = arr(result.items).map(compactCartItem);
      out.pricing = compactPricing(result.pricing) ?? null;
      out.eta_minutes = result.eta_minutes ?? null;
      out.requires_extra_confirmation = result.requires_extra_confirmation ?? null;
      if (truthy(result.extra_confirmation_reason)) out.extra_confirmation_reason = result.extra_confirmation_reason;
      if (truthy(result.next_step)) out.next_step = result.next_step;
      return out;
    }

    case 'place_order':
    case 'track_order':
    case 'cancel_order': {
      const out: Json = { ok };
      if (err) out.error = err;
      if (truthy(result.order)) out.order = compactOrder(result.order);
      if (name === 'track_order' && truthy(result.timeline)) {
        out.timeline = arr(result.timeline).map((s) => {
          const step = rec(s);
          return { status: step.status ?? null, at: step.at ?? null, reached: step.reached ?? null };
        });
      }
      if (truthy(result.message)) out.message = result.message;
      if (truthy(result.guidance)) out.guidance = result.guidance;
      return out;
    }

    case 'get_my_profile': {
      const out: Json = { ok: result.ok ?? null };
      for (const k of ['diet', 'allergens', 'city', 'address', 'budget', 'supported_cities', 'cuisines', 'guidance']) {
        if (result[k] !== undefined && result[k] !== null) out[k] = result[k];
      }
      return out;
    }

    default: {
      const out: Json = { ok };
      if (err) out.error = err;
      out.raw = result;
      return out;
    }
  }
}
