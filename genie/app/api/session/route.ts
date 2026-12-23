// Session broker: exchanges credentials (or a quick demo profile) for a Twiggy bearer token
// and keeps that token in an httpOnly cookie. The browser never sees the token.
import { NextResponse } from 'next/server';
import { backendUrl, TOKEN_COOKIE } from '@/lib/backend';

const MAX_AGE = 60 * 60 * 24 * 30;

type Body = {
  mode?: string;
  email?: string;
  password?: string;
  name?: string;
  diet?: string;
  allergens?: string[];
  city?: string;
  budget?: number | string;
};

function errorDetail(data: unknown, fallback: string): string {
  if (data && typeof data === 'object') {
    const d = (data as { detail?: unknown; message?: unknown }).detail;
    if (typeof d === 'string') return d;
    if (Array.isArray(d)) {
      const msgs = d.map((item) => (item && typeof item === 'object' && 'msg' in item ? String((item as { msg: unknown }).msg) : String(item)));
      if (msgs.length) return msgs.join('; ');
    }
    const msg = (data as { message?: unknown }).message;
    if (typeof msg === 'string') return msg;
  }
  return fallback;
}

export async function POST(req: Request) {
  let body: Body;
  try {
    body = (await req.json()) as Body;
  } catch {
    return NextResponse.json({ error: 'Invalid request body.' }, { status: 400 });
  }

  const mode = body.mode;
  let path: string;
  let payload: Record<string, unknown>;

  if (mode === 'login') {
    path = '/api/auth/login';
    payload = { email: body.email, password: body.password };
  } else if (mode === 'signup') {
    path = '/api/auth/signup';
    payload = {
      email: body.email,
      password: body.password,
      name: body.name || undefined,
      diet: body.diet || 'nonveg',
      allergens: body.allergens || [],
      city: body.city || 'Bengaluru',
      budget: Number(body.budget) || 500,
    };
  } else if (mode === 'eval') {
    path = '/api/eval/token';
    payload = {
      diet: body.diet || 'nonveg',
      allergens: body.allergens || [],
      city: body.city || 'Bengaluru',
      budget: Number(body.budget) || 500,
    };
  } else {
    return NextResponse.json({ error: 'Unknown sign-in mode.' }, { status: 400 });
  }

  let upstream: Response;
  try {
    upstream = await fetch(`${backendUrl()}${path}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
      cache: 'no-store',
    });
  } catch {
    return NextResponse.json(
      { error: `Cannot reach the Twiggy backend at ${backendUrl()}. Is it running, and is TWIGGY_API_URL set?` },
      { status: 502 },
    );
  }

  const data = (await upstream.json().catch(() => ({}))) as { token?: string; user?: unknown; profile?: unknown };
  if (!upstream.ok || !data.token) {
    return NextResponse.json({ error: errorDetail(data, 'Sign-in failed.') }, { status: upstream.ok ? 500 : upstream.status });
  }

  const token = data.token;
  let profile: unknown = data.user ?? data.profile ?? null;
  try {
    const me = await fetch(`${backendUrl()}/api/me`, { headers: { Authorization: `Bearer ${token}` }, cache: 'no-store' });
    if (me.ok) {
      const j = (await me.json()) as { user?: unknown };
      profile = j.user ?? profile;
    }
  } catch {
    // profile stays as returned by the auth endpoint
  }

  const res = NextResponse.json({ ok: true, profile });
  res.cookies.set(TOKEN_COOKIE, token, {
    httpOnly: true,
    sameSite: 'lax',
    secure: process.env.NODE_ENV === 'production',
    path: '/',
    maxAge: MAX_AGE,
  });
  return res;
}

export async function DELETE() {
  const res = NextResponse.json({ ok: true });
  res.cookies.set(TOKEN_COOKIE, '', {
    httpOnly: true,
    sameSite: 'lax',
    secure: process.env.NODE_ENV === 'production',
    path: '/',
    maxAge: 0,
  });
  return res;
}
