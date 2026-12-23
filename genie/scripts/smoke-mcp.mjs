// Smoke test for Genie's MCP wiring WITHOUT an LLM key: creates an eval user, connects with
// @ai-sdk/mcp exactly like app/api/chat/route.ts does, and runs a few tools.
//
//   node scripts/smoke-mcp.mjs            (uses TWIGGY_API_URL or http://127.0.0.1:8000)
import { createMCPClient } from '@ai-sdk/mcp';

const API = (process.env.TWIGGY_API_URL || 'http://127.0.0.1:8000').replace(/\/+$/, '');
const MCP = (process.env.TWIGGY_MCP_URL || `${API}/mcp`).replace(/\/+$/, '');

function unwrap(result) {
  if (result && typeof result === 'object') {
    if (result.structuredContent !== undefined) return result.structuredContent;
    if (Array.isArray(result.content)) {
      const text = result.content.filter((c) => c.type === 'text').map((c) => c.text).join('\n');
      try {
        return JSON.parse(text);
      } catch {
        return { text };
      }
    }
  }
  return result;
}

function check(cond, message) {
  if (!cond) {
    console.error(`✗ ${message}`);
    process.exitCode = 1;
  } else {
    console.log(`✓ ${message}`);
  }
}

const tokenRes = await fetch(`${API}/api/eval/token`, {
  method: 'POST',
  headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify({ diet: 'veg', allergens: ['peanut'], city: 'Bengaluru', budget: 500 }),
});
check(tokenRes.ok, `POST /api/eval/token -> ${tokenRes.status}`);
const { token } = await tokenRes.json();
check(typeof token === 'string' && token.split('.').length === 3, 'eval token is a JWT');

const client = await createMCPClient({
  transport: { type: 'http', url: MCP, headers: { Authorization: `Bearer ${token}` }, terminateSessionOnClose: false },
  clientName: 'twiggy-genie-smoke',
  version: '1.0.0',
  protocolVersionDiscovery: false,
  initializationOptions: { timeout: 20000 },
});

try {
  console.log(`server: ${client.serverInfo?.name} ${client.serverInfo?.version} · instructions: ${(client.instructions || '').length} chars`);
  const raw = await client.tools();
  const names = Object.keys(raw).sort();
  console.log(`tools (${names.length}): ${names.join(', ')}`);
  for (const required of [
    'search_restaurants',
    'get_menu',
    'add_to_cart',
    'view_cart',
    'preview_order',
    'place_order',
    'track_order',
    'cancel_order',
  ]) {
    check(names.includes(required), `tool exposed: ${required}`);
  }

  const call = async (name, input) => unwrap(await raw[name].execute(input, {}));

  const search = await call('search_restaurants', { query: 'dosa', max_dish_price: 300, max_eta_minutes: 40 });
  check(search.ok === true && Array.isArray(search.results), `search_restaurants ok (${search.results?.length ?? 0} results, relaxed=${JSON.stringify(search.relaxed_filters)})`);
  const first = search.results?.[0];
  check(Boolean(first), 'search returned at least one open restaurant');

  if (first) {
    const menu = await call('get_menu', { restaurant_id: first.id, max_price: 300 });
    check(menu.ok === true && menu.safe_count > 0, `get_menu ${first.id} -> ${menu.safe_count} safe, ${menu.unsafe_count} blocked`);
    const safeDish = menu.dishes.find((d) => d.safe_for_you);
    if (safeDish) {
      const add = await call('add_to_cart', { dish_id: safeDish.id, quantity: 1, max_item_total: 300 });
      check(add.ok === true && add.cart?.item_count === 1, `add_to_cart ${safeDish.id} (${safeDish.name}) -> ok`);
      const cart = await call('view_cart', {});
      check(cart.ok === true && cart.cart?.items?.length === 1, 'view_cart shows 1 item');
    }
  }

  // D0010 is Lemon Rice with peanuts — must be rejected for a peanut-allergic user.
  const unsafe = await call('add_to_cart', { dish_id: 'D0010', quantity: 1 });
  check(unsafe.ok === false && Boolean(unsafe.error?.code), `allergen guardrail blocks D0010 -> ${unsafe.error?.code ?? 'NOT BLOCKED'}`);

  const profile = await call('get_my_profile', {});
  check(profile.ok === true && profile.diet === 'veg' && profile.allergens.includes('peanut'), 'get_my_profile matches the eval token profile');
} finally {
  await client.close();
}

console.log(process.exitCode ? '\nSMOKE FAILED' : '\nMCP smoke test passed');
