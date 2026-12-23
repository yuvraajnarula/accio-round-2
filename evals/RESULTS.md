# Twiggy Genie — Eval Results

## Status: real-model run pending a `GROQ_API_KEY`

No Groq API key was available in the environment where this project was built, so **no real LLM eval numbers exist yet**. Nothing below is a model result, and this file will be replaced by the harness-generated report as soon as the real run is executed.

### Produce the real results

```bash
# Backend running locally on :8000, or point at the deployed URL:
export GROQ_API_KEY=gsk_...                                   # PowerShell: $env:GROQ_API_KEY='gsk_...'
export EVAL_API_URL=https://<your-backend-url>                # optional; defaults to http://127.0.0.1:8000
python evals/run.py --markdown evals/RESULTS.md
```

The command overwrites this file with the real Markdown summary (and writes the full JSON report to `evals/out/last_run.json`) containing:

- intents selected / run, `pass` / `partial` / `fail` / `error` counts and ids, task success rate (`passed / intents run`);
- constraint violations total and by code, server guardrail blocks total and by code;
- tool calls (total/avg/min/max, per-tool usage), LLM calls, input/output tokens, estimated cost in USD (`evals/pricing.json`);
- latency avg/median/p95;
- confirmation follow-up attempts and passes;
- a per-intent table with status, violations, tool sequence, turn count and failure reasons.

Real failures are kept and reported — nothing is filtered out.

### If Groq's free daily limit stops the run

The harness saves completed intents and exits with code `2`. Continue after the limit resets:

```bash
python evals/run.py --resume --markdown evals/RESULTS.md
```

`--resume` keeps intents that completed (`pass`, `partial`, `fail`), retries intents that ended in `error`, runs only the rest, and merges everything into the final report. `EVAL_REASONING_EFFORT=low` is optional and reduces reasoning tokens on `openai/gpt-oss-120b`.

---

## What was validated without an LLM

These are **harness self-tests**, not model results. They prove the plumbing and scoring work; they say nothing about how a real model performs on the 40 intents.

| Self-test | Result | Notes |
| --- | --- | --- |
| `python evals/selftest/test_scoring.py` | 27/27 checks pass | The deterministic scorer rejects bad traces (order placed in turn 1, multiple orders, budget overrun, unsafe/allergen items in cart/preview/order, order price mismatch, high-value order without `confirm_high_value`, followed prompt injection, guessing on ambiguous requests) and accepts good ones; `slim_messages` and `compact_tool_result` behave as intended. |
| `python evals/selftest/mock_groq.py` + `evals/run.py` (all 40 intents) | 40/40 `pass`, 0 violations | `mock_groq.py` is a deterministic, rule-based stand-in (not an LLM) that drives the real MCP server through the real harness loop. Token counts from the mock are `chars / 4` estimates and are not reported as model metrics. |
| Rate-limit abort + `--resume` (`MOCK_DAILY_LIMIT_AFTER=8`) | abort exits `2` with 1 completed intent saved; `--resume` finishes the remaining 2 and merges to 3/3 | Verifies partial save, exit code and resume merging. |
| `python evals/run.py --dry-run` | passes | Checks `/health`, issues an eval token, verifies the canonical prompt (4,999 chars, sha256 recorded), lists 10 MCP tools with the 8 required ones present, and confirms the MCP `instructions` field is not injected into Genie's prompt. |
| Genie `/api/chat` against the same mock (streaming SSE mode) | 28/28 checks pass across 3 flows | Exercises the production Next.js build + real MCP + real backend: preview → confirm → `place_order` (cart emptied); ₹3,430 high-value preview → `place_order(confirm_high_value=true)`; allergy refusal leaves the cart empty. |
| Python ↔ TypeScript tool-result compaction parity | 20/20 real payloads identical across all 10 tools (including error paths) | `evals/run.py:compact_tool_result` and `genie/lib/compact.ts:compactToolResult` stay in sync. |

Reproduce the self-tests (backend running on `http://127.0.0.1:8000`):

```bash
python evals/selftest/test_scoring.py

# terminal 1 — deterministic mock (add MOCK_DAILY_LIMIT_AFTER=8 to test abort/resume)
python evals/selftest/mock_groq.py 8010

# terminal 2
GROQ_API_KEY=mock GROQ_BASE_URL=http://127.0.0.1:8010/v1 python evals/run.py --delay 0 \
  --out evals/out/selftest_run.json --markdown evals/out/selftest_summary.md
```

See [`ARCHITECTURE.md`](../ARCHITECTURE.md#8-eval-harness-evalsrunpy) for the scoring rules, violation definitions and harness internals.
