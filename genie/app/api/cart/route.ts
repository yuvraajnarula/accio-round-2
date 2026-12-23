// Live cart panel feed: proxies the user's cart from the Twiggy backend (same data view_cart returns over MCP).
import { NextResponse } from 'next/server';
import { backendUrl, getToken } from '@/lib/backend';

export const dynamic = 'force-dynamic';

export async function GET() {
  const token = await getToken();
  if (!token) return NextResponse.json({ error: 'Not signed in.' }, { status: 401 });
  try {
    const r = await fetch(`${backendUrl()}/api/cart`, {
      headers: { Authorization: `Bearer ${token}` },
      cache: 'no-store',
    });
    const data = await r.json().catch(() => ({}));
    if (!r.ok) {
      return NextResponse.json({ error: data?.error?.message || 'Could not load the cart.' }, { status: r.status });
    }
    return NextResponse.json(data);
  } catch {
    return NextResponse.json({ error: 'Twiggy backend unreachable.' }, { status: 502 });
  }
}
