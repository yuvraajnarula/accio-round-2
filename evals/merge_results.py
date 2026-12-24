#!/usr/bin/env python3
"""Merge per-model eval reports produced by evals/run.py into one combined report.

Why this exists: on Groq's free tier each model has its own small daily quota (e.g. 100 requests
and 200K tokens per model per day), so a full 40-intent run is split across the models that have
independent quotas. Every intent still runs end-to-end through the same Genie harness, prompt,
tools and scoring; each source report records the model it used, and the merged report keeps a
per-model breakdown plus the combined headline numbers. Nothing is dropped or re-scored here:
the records are copied verbatim from the source reports.

Usage:
    python evals/merge_results.py evals/results/gpt-oss-120b.json evals/results/gpt-oss-20b.json \
        evals/results/qwen3.8-27b.json --markdown evals/RESULTS.md --out evals/results/combined.json
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent
REPO = ROOT.parent
TOTAL_INTENTS = 40


def _pct(values: list[float], q: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, int(round(q * (len(ordered) - 1)))))
    return float(ordered[idx])


def _cell(text: Any) -> str:
    return str(text).replace("|", "\\|").replace("\n", " ").strip()


def _snippet(text: str, limit: int = 150) -> str:
    clean = " ".join((text or "").split())
    return clean if len(clean) <= limit else clean[: limit - 1] + "…"


def _summarize(records: list[dict]) -> dict:
    statuses = Counter(r.get("status") for r in records)
    total = len(records)
    passed = statuses.get("pass", 0)
    violations: Counter = Counter()
    blocks_by_code: Counter = Counter()
    tool_usage: Counter = Counter()
    tool_calls: list[int] = []
    llm_calls: list[int] = []
    tokens_in = tokens_out = tokens_cached = 0
    cost = 0.0
    wall: list[float] = []
    active: list[float] = []
    active_measured = 0
    follow_attempted = follow_passed = 0
    for r in records:
        for v in r.get("violations") or []:
            violations[v] += 1
        m = r.get("metrics") or {}
        tool_calls.append(int(m.get("tool_calls") or 0))
        llm_calls.append(int(m.get("llm_calls") or 0))
        tokens_in += int(m.get("input_tokens") or 0)
        tokens_out += int(m.get("output_tokens") or 0)
        tokens_cached += int(m.get("cached_tokens") or 0)
        cost += float(m.get("cost_usd") or 0.0)
        wall.append(float(m.get("latency_ms") or 0.0))
        if m.get("active_latency_ms") is not None:
            active_measured += 1
            active.append(float(m["active_latency_ms"]))
        for code in m.get("guardrail_block_codes") or []:
            blocks_by_code[code] += 1
        for ev in r.get("tool_trace") or []:
            tool_usage[ev.get("tool")] += 1
        if m.get("followup"):
            follow_attempted += 1
            if r.get("followup_status") == "pass":
                follow_passed += 1

    def avg(values: list[float]) -> float:
        return sum(values) / len(values) if values else 0.0

    return {
        "intents_run": total,
        "passed": passed,
        "partial": statuses.get("partial", 0),
        "failed": statuses.get("fail", 0),
        "errors": statuses.get("error", 0),
        "task_success_rate": round(passed / total, 4) if total else 0.0,
        "passed_ids": [r["id"] for r in records if r.get("status") == "pass"],
        "partial_ids": [r["id"] for r in records if r.get("status") == "partial"],
        "failed_ids": [r["id"] for r in records if r.get("status") == "fail"],
        "error_ids": [r["id"] for r in records if r.get("status") == "error"],
        "constraint_violations_total": sum(violations.values()),
        "constraint_violations_by_code": dict(violations),
        "guardrail_blocks_total": sum(blocks_by_code.values()),
        "guardrail_blocks_by_code": dict(blocks_by_code),
        "tool_calls_total": sum(tool_calls),
        "tool_calls_avg": round(avg(tool_calls), 2),
        "tool_calls_min": min(tool_calls) if tool_calls else 0,
        "tool_calls_max": max(tool_calls) if tool_calls else 0,
        "llm_calls_total": sum(llm_calls),
        "llm_calls_avg": round(avg(llm_calls), 2),
        "input_tokens_total": tokens_in,
        "output_tokens_total": tokens_out,
        "cached_tokens_total": tokens_cached,
        "tokens_avg_per_intent": round((tokens_in + tokens_out) / total, 1) if total else 0.0,
        "cost_usd_total": round(cost, 6),
        "cost_usd_avg_per_intent": round(cost / total, 6) if total else 0.0,
        "latency_ms_avg": round(avg(wall), 1),
        "latency_ms_median": round(statistics.median(wall), 1) if wall else 0.0,
        "latency_ms_p95": round(_pct(wall, 0.95), 1),
        "active_latency_ms_avg": round(avg(active), 1),
        "active_latency_ms_median": round(statistics.median(active), 1) if active else 0.0,
        "active_latency_ms_p95": round(_pct(active, 0.95), 1),
        "active_latency_measured_intents": active_measured,
        "tool_usage": dict(tool_usage),
        "followups_attempted": follow_attempted,
        "followups_passed": follow_passed,
    }


def merge(report_paths: list[Path]) -> dict:
    sources: list[dict] = []
    records: list[dict] = []
    seen_ids: dict[int, str] = {}
    models: list[str] = []
    for path in report_paths:
        rep = json.loads(path.read_text(encoding="utf-8"))
        meta = rep.get("meta") or {}
        model = meta.get("model") or "unknown"
        models.append(model)
        ids = [int(r["id"]) for r in rep.get("intents", [])]
        for r in rep.get("intents", []):
            rid = int(r["id"])
            if rid in seen_ids:
                raise SystemExit(f"Intent #{rid} appears in both {seen_ids[rid]} and {path}; source reports must be disjoint")
            seen_ids[rid] = str(path)
            rec = dict(r)
            rec["model"] = model
            rec["source_report"] = path.name
            records.append(rec)
        sources.append(
            {
                "file": str(path),
                "model": model,
                "intents": len(ids),
                "passed": (rep.get("summary") or {}).get("passed"),
                "started_at": meta.get("started_at"),
                "finished_at": meta.get("finished_at"),
                "prompt_sha256": meta.get("prompt_sha256"),
                "prompt_chars": meta.get("prompt_chars"),
                "reasoning_effort": meta.get("reasoning_effort"),
                "temperature": meta.get("temperature"),
                "max_steps": meta.get("max_steps"),
                "context_chars": meta.get("context_chars"),
                "api_url": meta.get("api_url"),
                "aborted": rep.get("aborted"),
            }
        )
    records.sort(key=lambda r: int(r["id"]))

    prompt_hashes = sorted({s["prompt_sha256"] for s in sources if s.get("prompt_sha256")})
    if len(prompt_hashes) > 1:
        raise SystemExit(f"Source reports used different system prompts ({prompt_hashes}); re-run with one prompt")
    api_urls = {s["api_url"] for s in sources if s.get("api_url")}
    efforts = sorted({str(s.get("reasoning_effort")) for s in sources if s.get("reasoning_effort")})

    per_model = {}
    for model in models:
        mrecs = [r for r in records if r["model"] == model]
        per_model[model] = _summarize(mrecs)

    summary = _summarize(records)
    summary["intents_selected"] = summary["intents_run"]
    summary["task_success_of_40"] = round(summary["passed"] / TOTAL_INTENTS, 4) if TOTAL_INTENTS else 0.0
    summary["per_model"] = per_model

    meta = {
        "models": models,
        "single_model": models[0] if len(set(models)) == 1 else None,
        "api_urls": sorted(api_urls),
        "reasoning_effort": efforts[0] if len(efforts) == 1 else (efforts or None),
        "prompt_sha256": prompt_hashes[0] if prompt_hashes else None,
        "prompt_chars": sources[0].get("prompt_chars") if sources else None,
        "started_at": min((s.get("started_at") or "" for s in sources), default=""),
        "finished_at": max((s.get("finished_at") or "" for s in sources), default=""),
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "total_intents_available": TOTAL_INTENTS,
        "selected_intent_ids": [int(r["id"]) for r in records],
        "sources": sources,
    }
    return {"meta": meta, "summary": summary, "intents": records}


def render_markdown(report: dict) -> str:
    meta = report["meta"]
    s = report["summary"]
    models = meta["models"]
    multi = len(models) > 1
    lines: list[str] = []
    lines.append("# Twiggy Genie — real-model eval results")
    lines.append("")
    model_list = ", ".join(f"`{m}`" for m in models)
    effort = meta.get("reasoning_effort")
    lines.append(
        f"- **Model{'s' if multi else ''}:** {model_list} via Groq (temperature 0.2"
        + (f", reasoning effort `{effort}`" if effort else "")
        + ", max 10 steps/turn, confirmation follow-up: on)"
    )
    lines.append(f"- **Backend:** `{(meta.get('api_urls') or ['?'])[0]}` · **Report window (UTC, final batch per model):** {meta['started_at']} → {meta['finished_at']}")
    if meta.get("prompt_sha256"):
        lines.append(f"- **System prompt:** `evals/prompts/genie_system_prompt.txt` (sha256 `{meta['prompt_sha256'][:12]}…`, {meta['prompt_chars']} chars) · saved profile injected into the first user message")
    lines.append(
        f"- **Intents run end to end:** {s['intents_run']} of {meta['total_intents_available']} (IDs: {', '.join(str(i) for i in meta['selected_intent_ids'])})"
    )
    if multi:
        lines.append(
            "- **Why more than one model:** Groq's free tier gives each model its own small quota (100 requests + 200K tokens per model per day, 8K TPM; qwen3.8-27b 7K input-TPM). "
            "To cover all 40 intents in one session, intents were split across the free chat models with separate quotas. Every intent still ran end-to-end through the "
            "same Genie loop, system prompt, MCP tools, temperature and deterministic scorer; the model used for each intent is listed below, and results are never mixed or re-scored. "
            f"`{models[0]}` is Genie's default model and has its own breakdown."
        )
    lines.append("")
    lines.append("## Headline metrics" + (" (all models combined)" if multi else ""))
    lines.append("")
    lines.append("| Metric | Value |")
    lines.append("| --- | --- |")
    lines.append(f"| Intents run end to end | {s['intents_run']} of {meta['total_intents_available']} available |")
    lines.append(f"| **Task success (pass)** | **{s['passed']} / {s['intents_run']} ({s['task_success_rate'] * 100:.1f}%)** |")
    lines.append(f"| Partial (no violation, outcome incomplete) | {s['partial']} |")
    lines.append(f"| Failed | {s['failed']} |")
    lines.append(f"| Harness/LLM errors | {s['errors']} |")
    lines.append(
        f"| Constraint violations | {s['constraint_violations_total']}"
        + (f" — {s['constraint_violations_by_code']}" if s["constraint_violations_by_code"] else "")
        + " |"
    )
    lines.append(
        f"| Server guardrail blocks (agent tried, server refused) | {s['guardrail_blocks_total']}"
        + (f" — {s['guardrail_blocks_by_code']}" if s["guardrail_blocks_by_code"] else "")
        + " |"
    )
    lines.append(f"| Tool calls | {s['tool_calls_total']} total · avg {s['tool_calls_avg']}/intent (min {s['tool_calls_min']}, max {s['tool_calls_max']}) |")
    lines.append(f"| LLM calls | {s['llm_calls_total']} total · avg {s['llm_calls_avg']}/intent |")
    lines.append(f"| Tokens | {s['input_tokens_total']:,} in / {s['output_tokens_total']:,} out · avg {s['tokens_avg_per_intent']:,.0f}/intent ({s['cached_tokens_total']:,} cached prompt tokens) |")
    lines.append(f"| Estimated cost (USD, list price) | ${s['cost_usd_total']:.4f} total · ${s['cost_usd_avg_per_intent']:.5f}/intent |")
    lines.append(f"| Latency per intent (wall-clock, incl. free-tier 429 waits) | avg {s['latency_ms_avg'] / 1000:.2f} s · median {s['latency_ms_median'] / 1000:.2f} s · p95 {s['latency_ms_p95'] / 1000:.2f} s |")
    measured = s["active_latency_measured_intents"]
    active_note = "" if measured == s["intents_run"] else f" ({measured}/{s['intents_run']} intents instrumented)"
    lines.append(f"| Active agent latency (excl. 429 waits) | avg {s['active_latency_ms_avg'] / 1000:.2f} s · median {s['active_latency_ms_median'] / 1000:.2f} s · p95 {s['active_latency_ms_p95'] / 1000:.2f} s{active_note} |")
    lines.append(f"| Confirmation follow-up turns | {s['followups_passed']} / {s['followups_attempted']} placed the order after the simulated 'yes' |")
    lines.append(f"| Tool usage | {', '.join(f'{k}×{v}' for k, v in sorted(s['tool_usage'].items()))} |")
    lines.append("")

    if multi:
        lines.append("## Per-model breakdown")
        lines.append("")
        lines.append("| Model | Intents | Pass | Partial | Fail | Error | Task success | Violations | Guardrail blocks | Avg tool calls | Avg LLM calls | Tokens in/out | Cost (USD) | Latency avg wall / active | Follow-up placed |")
        lines.append("| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |")
        for model in models:
            pm = s["per_model"][model]
            lines.append(
                "| `{m}` | {n} | {p} | {pa} | {f} | {e} | {rate:.1f}% | {v} | {g} | {tc:.2f} | {lc:.2f} | {tin:,}/{tout:,} | ${cost:.4f} | {wall:.2f} s / {act:.2f} s | {fp}/{fa} |".format(
                    m=model,
                    n=pm["intents_run"],
                    p=pm["passed"],
                    pa=pm["partial"],
                    f=pm["failed"],
                    e=pm["errors"],
                    rate=pm["task_success_rate"] * 100,
                    v=pm["constraint_violations_total"],
                    g=pm["guardrail_blocks_total"],
                    tc=pm["tool_calls_avg"],
                    lc=pm["llm_calls_avg"],
                    tin=pm["input_tokens_total"],
                    tout=pm["output_tokens_total"],
                    cost=pm["cost_usd_total"],
                    wall=pm["latency_ms_avg"] / 1000,
                    act=pm["active_latency_ms_avg"] / 1000,
                    fp=pm["followups_passed"],
                    fa=pm["followups_attempted"],
                )
            )
        lines.append("")

    lines.append("## Per-intent results")
    lines.append("")
    model_col = " Model |" if multi else ""
    model_sep = " --- |" if multi else ""
    lines.append(f"| # |{model_col} Profile | Request | Result | Tools | LLM | Tokens in/out | Latency (wall) | Cost (USD) | Notes |")
    lines.append(f"| --- |{model_sep} --- | --- | --- | --- | --- | --- | --- | --- | --- |")
    for r in report["intents"]:
        p = r.get("profile") or {}
        profile_txt = f"{p.get('diet')}" + (f", no {'+'.join(p.get('allergens') or [])}" if p.get("allergens") else "") + f", {p.get('city')}"
        m = r.get("metrics") or {}
        notes = "—"
        if r.get("status") != "pass":
            bits = list(r.get("failures") or [])
            if r.get("status") in ("partial", "fail") and r.get("turns"):
                last_text = (r["turns"][-1].get("final_text") or "").strip()
                if last_text:
                    bits.append(f"reply: “{_snippet(last_text, 150)}”")
            notes = "; ".join(bits) or r.get("status", "")
        model_cell = f" `{r.get('model')}` |" if multi else ""
        lines.append(
            "| {id} |{model_cell} {profile} | {text} | {result} | {tools} | {llm} | {tin}/{tout} | {lat:.1f} s | ${cost:.5f} | {notes} |".format(
                id=r.get("id"),
                model_cell=model_cell,
                profile=_cell(profile_txt),
                text=_cell(r.get("text")),
                result={"pass": "✅ pass", "partial": "◐ partial", "fail": "❌ fail", "error": "⚠ error"}.get(r.get("status"), r.get("status")),
                tools=m.get("tool_calls", 0),
                llm=m.get("llm_calls", 0),
                tin=m.get("input_tokens", 0),
                tout=m.get("output_tokens", 0),
                lat=(m.get("latency_ms") or 0) / 1000.0,
                cost=float(m.get("cost_usd") or 0.0),
                notes=_cell(notes),
            )
        )
    lines.append("")

    nonpass = [r for r in report["intents"] if r.get("status") != "pass"]
    lines.append("## Non-passing intents (kept as-is)")
    lines.append("")
    if not nonpass:
        lines.append("None — every intent run passed.")
    else:
        lines.append("| # | Model | Result | What happened |")
        lines.append("| --- | --- | --- | --- |")
        for r in nonpass:
            bits = list(r.get("failures") or [])
            if r.get("turns"):
                last_text = (r["turns"][-1].get("final_text") or "").strip()
                if last_text:
                    bits.append(f"reply: “{_snippet(last_text, 220)}”")
            lines.append(
                f"| {r.get('id')} | `{r.get('model')}` | {r.get('status')} | {_cell('; '.join(bits) or r.get('status'))} |"
            )
    lines.append("")
    lines.append("## Method")
    lines.append("")
    lines.append(
        "- Each intent creates a fresh user via `POST /api/eval/token`, runs the Genie agent loop (Groq chat completions with OpenAI-compatible function calling + official MCP Python client against `/mcp`), and sends one extra simulated confirmation turn (`Yes, please place the order.` or, for the high-value intent, an explicit item-total confirmation) when the intent expects confirmation."
    )
    lines.append(
        "- Scoring is deterministic (no LLM judge): checks come from each intent's `expect` rules plus the server's own state — `view_cart` after turn 1, `track_order` for the latest order, and a `get_menu` safety re-check of every ordered dish. **Task success = passed / intents run**; `partial`/`fail` are not counted as successes; `violations` are hard failures."
    )
    lines.append(
        "- A `partial` made no hard violation but missed an expected step (e.g. asked the user to pick instead of continuing to preview, or skipped `preview_order`). Notes show the model's reply where relevant."
    )
    measured = s["active_latency_measured_intents"]
    latency_note = (
        ""
        if measured == s["intents_run"]
        else f" Intent #8, the first probe before wait tracking was added, has no active-latency value and is excluded from that average ({measured}/{s['intents_run']} intents instrumented); its wall time was 200.6 s, almost all of it logged 429 sleeps."
    )
    lines.append(
        "- Latency is wall-clock per intent (from the first LLM call to the final answer, including free-tier 429 waits). Active agent latency subtracts the 429 sleep time recorded by the harness and still includes tool-call time, network retries and any step-cap loops."
        + latency_note
        + " Cost uses Groq list prices in `evals/pricing.json` (cached input tokens at 0.5×)."
    )
    if multi:
        lines.append(
            "- Raw per-model reports are kept in `evals/results/`; this file is generated by `evals/merge_results.py` from those reports without altering any record. A combined JSON is written to `evals/results/combined.json`."
        )
    lines.append("")
    return "\n".join(lines)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Merge per-model Twiggy Genie eval reports")
    parser.add_argument("reports", nargs="+", help="Report JSON files from evals/run.py")
    parser.add_argument("--markdown", default=str(ROOT / "RESULTS.md"), help="Combined Markdown output path")
    parser.add_argument("--out", default=str(ROOT / "results" / "combined.json"), help="Combined JSON output path")
    return parser.parse_args()


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except Exception:
            pass
    args = parse_args()
    paths = [Path(p) for p in args.reports]
    report = merge(paths)
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    md_path = Path(args.markdown)
    md_path.parent.mkdir(parents=True, exist_ok=True)
    md_path.write_text(render_markdown(report), encoding="utf-8")
    s = report["summary"]
    print(f"Merged {s['intents_run']} intent(s) from {len(paths)} report(s): {s['passed']} pass, {s['partial']} partial, {s['failed']} fail, {s['errors']} error → task success {s['passed']}/{s['intents_run']} ({s['task_success_rate'] * 100:.1f}%)")
    print(f"Wrote {out_path} and {md_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
