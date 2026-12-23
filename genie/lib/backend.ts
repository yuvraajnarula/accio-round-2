// Server-side helpers for talking to the Twiggy backend. Never import this from a client component.
import { cookies } from 'next/headers';
import type { Profile } from './types';

export type { Profile };

export const TOKEN_COOKIE = 'twiggy_token';

export function backendUrl(): string {
  return (process.env.TWIGGY_API_URL || 'http://127.0.0.1:8000').replace(/\/+$/, '');
}

export function mcpUrl(): string {
  return (process.env.TWIGGY_MCP_URL || `${backendUrl()}/mcp`).replace(/\/+$/, '');
}

export async function getToken(): Promise<string | null> {
  const store = await cookies();
  return store.get(TOKEN_COOKIE)?.value ?? null;
}

export async function getProfile(token: string): Promise<Profile | null> {
  try {
    const r = await fetch(`${backendUrl()}/api/me`, {
      headers: { Authorization: `Bearer ${token}` },
      cache: 'no-store',
    });
    if (!r.ok) return null;
    const data = (await r.json()) as { user?: Profile };
    return data.user ?? null;
  } catch {
    return null;
  }
}
