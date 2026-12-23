'use client';

import { useState, type FormEvent } from 'react';

const CITIES = ['Bengaluru', 'Mumbai', 'Delhi', 'Hyderabad', 'Pune', 'Chennai'];
const DIETS = [
  { value: 'jain', label: 'Jain', hint: 'Strictest — no root vegetables, onion or garlic' },
  { value: 'veg', label: 'Vegetarian', hint: 'No meat, fish or egg' },
  { value: 'eggetarian', label: 'Eggetarian', hint: 'Vegetarian plus egg dishes' },
  { value: 'nonveg', label: 'Non-vegetarian', hint: 'Anything safe for your allergens' },
];
const ALLERGENS = ['peanut', 'dairy', 'gluten', 'egg', 'shellfish', 'soy', 'tree_nut'];

type Mode = 'quick' | 'login' | 'signup';

export default function LoginPage() {
  const [mode, setMode] = useState<Mode>('quick');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [name, setName] = useState('');
  const [diet, setDiet] = useState('veg');
  const [city, setCity] = useState('Bengaluru');
  const [budget, setBudget] = useState(500);
  const [allergens, setAllergens] = useState<string[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const toggleAllergen = (a: string) => {
    setAllergens((prev) => (prev.includes(a) ? prev.filter((x) => x !== a) : [...prev, a]));
  };

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    setBusy(true);
    try {
      const payload =
        mode === 'login'
          ? { mode: 'login', email, password }
          : mode === 'signup'
            ? { mode: 'signup', email, password, name, diet, allergens, city, budget }
            : { mode: 'eval', diet, allergens, city, budget };
      const r = await fetch('/api/session', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
      const data = await r.json().catch(() => ({}));
      if (!r.ok) {
        setError(typeof data?.error === 'string' ? data.error : 'Sign-in failed.');
        setBusy(false);
        return;
      }
      window.location.assign('/');
    } catch {
      setError('Could not reach the Genie server. Is it running?');
      setBusy(false);
    }
  };

  return (
    <div className="login-page">
      <div className="login-card">
        <div className="login-brand">
          <span className="brand-mark" aria-hidden="true">
            ✦
          </span>
          <div>
            <div className="brand-name">Twiggy Genie</div>
            <div className="brand-sub">Safe food ordering, confirmed by you.</div>
          </div>
        </div>

        <div className="login-tabs" role="tablist" aria-label="Sign-in mode">
          <button type="button" role="tab" aria-selected={mode === 'quick'} className={`login-tab ${mode === 'quick' ? 'active' : ''}`} onClick={() => setMode('quick')}>
            Quick profile
          </button>
          <button type="button" role="tab" aria-selected={mode === 'login'} className={`login-tab ${mode === 'login' ? 'active' : ''}`} onClick={() => setMode('login')}>
            Sign in
          </button>
          <button type="button" role="tab" aria-selected={mode === 'signup'} className={`login-tab ${mode === 'signup' ? 'active' : ''}`} onClick={() => setMode('signup')}>
            Create account
          </button>
        </div>

        <form onSubmit={submit} className="login-form">
          {mode === 'quick' && (
            <p className="hint">
              Spin up a throwaway Twiggy profile with the same contract as <code>POST /api/eval/token</code> — no
              signup needed. Your diet, allergens and city are enforced by the server.
            </p>
          )}

          {mode === 'login' && (
            <>
              <label className="field">
                <span className="label">Email</span>
                <input className="input" type="email" required value={email} onChange={(e) => setEmail(e.target.value)} placeholder="you@example.com" autoComplete="email" />
              </label>
              <label className="field">
                <span className="label">Password</span>
                <input className="input" type="password" required value={password} onChange={(e) => setPassword(e.target.value)} placeholder="••••••••" autoComplete="current-password" />
              </label>
            </>
          )}

          {mode === 'signup' && (
            <>
              <div className="field-row">
                <label className="field">
                  <span className="label">Name</span>
                  <input className="input" value={name} onChange={(e) => setName(e.target.value)} placeholder="Your name" autoComplete="name" />
                </label>
                <label className="field">
                  <span className="label">Email</span>
                  <input className="input" type="email" required value={email} onChange={(e) => setEmail(e.target.value)} placeholder="you@example.com" autoComplete="email" />
                </label>
              </div>
              <label className="field">
                <span className="label">Password (min 6 characters)</span>
                <input className="input" type="password" required minLength={6} value={password} onChange={(e) => setPassword(e.target.value)} placeholder="••••••••" autoComplete="new-password" />
              </label>
            </>
          )}

          {mode !== 'login' && (
            <>
              <div className="field-row">
                <label className="field">
                  <span className="label">City</span>
                  <select className="input" value={city} onChange={(e) => setCity(e.target.value)}>
                    {CITIES.map((c) => (
                      <option key={c} value={c}>
                        {c}
                      </option>
                    ))}
                  </select>
                </label>
                <label className="field">
                  <span className="label">Default budget (₹ item total)</span>
                  <input className="input" type="number" min={50} max={100000} step={50} value={budget} onChange={(e) => setBudget(Number(e.target.value) || 500)} />
                </label>
              </div>

              <label className="field">
                <span className="label">Diet</span>
                <select className="input" value={diet} onChange={(e) => setDiet(e.target.value)}>
                  {DIETS.map((d) => (
                    <option key={d.value} value={d.value}>
                      {d.label}
                    </option>
                  ))}
                </select>
                <span className="hint">{DIETS.find((d) => d.value === diet)?.hint}</span>
              </label>

              <div className="field">
                <span className="label">Allergens (the kitchen fails closed if a dish is ambiguous)</span>
                <div className="allergen-grid">
                  {ALLERGENS.map((a) => (
                    <button
                      type="button"
                      key={a}
                      className={`allergen-toggle ${allergens.includes(a) ? 'on' : ''}`}
                      aria-pressed={allergens.includes(a)}
                      onClick={() => toggleAllergen(a)}
                    >
                      {allergens.includes(a) ? '✓ ' : ''}
                      {a.replace('_', ' ')}
                    </button>
                  ))}
                </div>
              </div>
            </>
          )}

          {error && <div className="error-box">{error}</div>}

          <button type="submit" className="submit" disabled={busy}>
            {busy ? 'Opening Genie…' : mode === 'login' ? 'Sign in' : mode === 'signup' ? 'Create account & chat' : 'Start chatting'}
          </button>
        </form>

        <div className="login-foot">
          <span>MCP endpoint <code>/mcp</code></span>
          <span>·</span>
          <span>Eval tokens <code>POST /api/eval/token</code></span>
        </div>
      </div>
    </div>
  );
}
