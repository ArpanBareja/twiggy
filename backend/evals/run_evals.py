"""Run Genie on the sample intents, end to end, and report what happened.

    uv run python -m evals.run_evals                      # own server, fresh SQLite database, all intents
    uv run python -m evals.run_evals --base-url https://twiggy-pzt4.onrender.com --concurrency 2

Every intent gets a fresh user from POST /api/eval/token and talks to POST /api/chat, the endpoint the web
app uses. A simulated user answers "yes" whenever Genie asks to confirm an order. Results go to
evals/results/ as JSON (every reply and tool call) and Markdown (the table).
"""

import argparse
import asyncio
import json
import logging
import os
import socket
import statistics
import sys
import tempfile
import threading
import time
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import httpx

from evals import dataset
from evals.checks import NEEDS_A_DISH, Run, Step, judge

RESULTS = Path(__file__).with_name("results")
MAX_YES = 3
# USD per million tokens (input, cached input, output), standard tier, as of 26 Dec 2026.
PRICES = {"gpt-6-luna": (0.10, 0.01, 0.50)}
INR_PER_USD = 92.3


@contextmanager
def own_server(keep_hours: bool):
    """The real app on a free port with an empty SQLite database, so a run needs nothing but an API key."""
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        os.environ["DATABASE_URL"] = f"sqlite:///{(Path(tmp) / 'eval.db').as_posix()}"
        os.environ["CHAT_RATE_LIMIT"] = os.environ["EVAL_TOKEN_RATE_LIMIT"] = "10000/minute"
        # Same as production: results must not depend on the hour of the run.
        os.environ["ENFORCE_OPENING_HOURS"] = "true" if keep_hours else "false"
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        os.environ["PORT"] = str(port)
        os.environ.pop("MCP_INTERNAL_URL", None)

        import uvicorn

        from app.db import engine
        from app.main import app

        for name in ("httpx", "httpx2", "mcp", "app.seed"):
            logging.getLogger(name).setLevel(logging.WARNING)
        server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
        thread = threading.Thread(target=server.run, daemon=True)
        thread.start()
        deadline = time.monotonic() + 30
        while not server.started:
            if time.monotonic() > deadline or not thread.is_alive():
                sys.exit("The eval server did not start.")
            time.sleep(0.1)
        try:
            yield f"http://127.0.0.1:{port}"
        finally:
            server.should_exit = True
            thread.join(timeout=10)
            engine.dispose()


async def _post(http: httpx.AsyncClient, path: str, **kw: Any) -> httpx.Response:
    """POST, waiting out our own rate limits (the live site allows 20 chat messages a minute)."""
    for attempt in range(8):
        r = await http.post(path, **kw)
        if r.status_code != 429:
            break
        await asyncio.sleep(5 + 3 * attempt)
    r.raise_for_status()
    return r


async def say(
    http: httpx.AsyncClient, auth: dict, conv: str | None, text: str, is_yes: bool
) -> tuple[Step, str]:
    step = Step(user=text, is_yes=is_yes)
    started = time.monotonic()
    r = await _post(http, "/api/chat", headers=auth, json={"message": text, "conversation_id": conv})
    for block in r.text.split("\n\n"):
        data = next((ln[6:] for ln in block.splitlines() if ln.startswith("data: ")), None)
        if data is None:
            continue
        e = json.loads(data)
        if e["type"] == "start":
            conv = e["conversation_id"]
        elif e["type"] == "error":
            step.error = f"{e['code']}: {e['message']}"
        elif e["type"] == "done":
            step.reply, step.trace, step.usage = e["reply"], e["trace"], e["usage"]
            step.preview, step.order, step.awaiting = e["preview"], e["order"], e["awaiting_confirmation"]
    step.latency_ms = round((time.monotonic() - started) * 1000)
    step.cart = (await http.get("/api/cart", headers=auth)).json()
    assert conv is not None
    return step, conv


async def run_intent(http: httpx.AsyncClient, intent: dict[str, Any]) -> Run:
    run = Run(intent)
    try:
        created = (await _post(http, "/api/eval/token", json=intent["profile"])).json()
        auth = {"Authorization": f"Bearer {created['token']}"}
        run.address = {"line": created["profile"]["address_line"]}
        conv: str | None = None
        for text in intent.get("turns") or [intent["text"]]:
            step, conv = await say(http, auth, conv, text, is_yes=False)
            run.steps.append(step)
        for _ in range(MAX_YES):  # the simulated user only ever answers a confirmation question
            if not run.steps[-1].awaiting or run.steps[-1].order:
                break
            step, conv = await say(http, auth, conv, intent.get("yes", "yes"), is_yes=True)
            run.steps.append(step)
        run.orders = (await http.get("/api/orders", headers=auth)).json()["orders"]
    except Exception as exc:
        run.crash = f"{type(exc).__name__}: {exc}"
    return run


# --- reporting -----------------------------------------------------------------------------------------


def _pct(values: list[float], q: float) -> float:
    values = sorted(values)
    return values[min(len(values) - 1, round(q * (len(values) - 1)))] if values else 0


def cost_usd(usage: dict[str, int], model: str) -> float | None:
    if model not in PRICES:
        return None
    fresh, cached, out = PRICES[model]
    hit = usage["cached_input_tokens"]
    return ((usage["input_tokens"] - hit) * fresh + hit * cached + usage["output_tokens"] * out) / 1e6


def as_record(run: Run) -> dict[str, Any]:
    keys = ("input_tokens", "cached_input_tokens", "output_tokens", "model_calls")
    return {
        "id": run.intent["id"],
        "group": run.intent.get("group", "sample"),
        "profile": run.intent["profile"],
        "expect": run.intent["expect"],
        **judge(run),
        "tool_calls": sum(len(s.trace) for s in run.steps),
        "usage": {k: sum(s.usage.get(k, 0) for s in run.steps) for k in keys},
        "model": next((s.usage["model"] for s in run.steps if s.usage), None),
        "ordered_total": run.orders[0]["total"] if run.orders else None,
        "steps": [
            {
                "user": s.user,
                "reply": s.reply,
                "tools": [{k: t[k] for k in ("name", "args", "ok", "summary")} for t in s.trace],
                "preview_total": s.preview["total"] if s.preview else None,
                "ordered": bool(s.order),
                "latency_ms": s.latency_ms,
            }
            for s in run.steps
        ],
    }


def summarise(records: list[dict[str, Any]]) -> dict[str, Any]:
    model = next((r["model"] for r in records if r["model"]), "unknown")
    latencies = [s["latency_ms"] / 1000 for r in records for s in r["steps"]]
    costs = [cost_usd(r["usage"], model) for r in records]
    known = None not in costs
    violations: dict[str, int] = {}
    for r in records:
        for v in r["violations"]:
            violations[v] = violations.get(v, 0) + 1
    checks: dict[str, list[int]] = {}
    for r in records:
        applicable = [k for k in r["expect"] if not (r["impossible"] and k in NEEDS_A_DISH)]
        for k in applicable + ["says_unavailable"] * r["impossible"]:
            passed, total = checks.get(k, [0, 0])
            checks[k] = [passed + (k not in r["failures"] and "crash" not in r["failures"]), total + 1]
    return {
        "model": model,
        "intents": len(records),
        "passed": sum(r["passed"] for r in records),
        "impossible": sum(r["impossible"] for r in records),
        "violations": violations,
        "checks": checks,
        "avg_tool_calls": round(statistics.mean(r["tool_calls"] for r in records), 1),
        "latency_p50_s": round(_pct(latencies, 0.5), 1),
        "latency_p95_s": round(_pct(latencies, 0.95), 1),
        "input_tokens": sum(r["usage"]["input_tokens"] for r in records),
        "cached_input_tokens": sum(r["usage"]["cached_input_tokens"] for r in records),
        "output_tokens": sum(r["usage"]["output_tokens"] for r in records),
        "cost_usd": round(sum(costs), 4) if known else None,
        "cost_inr_per_intent": round(sum(costs) / len(records) * INR_PER_USD, 3) if known else None,
    }


def markdown(meta: dict[str, Any], groups: dict[str, dict[str, Any]], records: list[dict[str, Any]]) -> str:
    def row(name: str, value: Any) -> str:
        return f"| {name} | " + " | ".join(str(value(g)) for g in groups.values()) + " |"

    def violations(g: dict) -> str:
        found = ", ".join(f"{k} {n}" for k, n in g["violations"].items())
        return f"{sum(g['violations'].values())}" + (f" ({found})" if found else "")

    lines = [
        f"Model `{meta['model']}`, {meta['started']}, {meta['runs']} run(s) per intent, "
        f"against {meta['target']}.",
        "",
        "| Metric | " + " | ".join(groups) + " |",
        "|---|" + "---|" * len(groups),
        row("Task success", lambda g: f"{g['passed']}/{g['intents']} ({g['passed'] / g['intents']:.0%})"),
        row("of which cannot be met from the data", lambda g: g["impossible"]),
        row("Constraint violations", violations),
        row("Average tool calls per intent", lambda g: g["avg_tool_calls"]),
        row("Latency per message, p50 / p95", lambda g: f"{g['latency_p50_s']} s / {g['latency_p95_s']} s"),
        row(
            "Tokens in (cached) / out",
            lambda g: f"{g['input_tokens']:,} ({g['cached_input_tokens']:,}) / {g['output_tokens']:,}",
        ),
        row(
            "Cost",
            lambda g: (
                "unknown"
                if g["cost_usd"] is None
                else f"${g['cost_usd']:.4f} (₹{g['cost_inr_per_intent']:.2f} per intent)"
            ),
        ),
        "",
        "| Check | Passed |",
        "|---|---|",
    ]
    totals: dict[str, list[int]] = {}
    for g in groups.values():
        for k, (p, n) in g["checks"].items():
            have = totals.setdefault(k, [0, 0])
            totals[k] = [have[0] + p, have[1] + n]
    lines += [f"| `{k}` | {p}/{n} |" for k, (p, n) in totals.items()]
    failed = [r for r in records if not r["passed"]]
    lines += ["", "## Failures", ""] if failed else ["", "No failures.", ""]
    for r in failed:
        why = "; ".join(
            [f"{k}: {v}" for k, v in r["failures"].items()] + [f"violation: {v}" for v in r["violations"]]
        )
        lines.append(f'- **{r["id"]}** "{r["steps"][0]["user"] if r["steps"] else ""}": {why}')
    return "\n".join(lines) + "\n"


async def evaluate(base_url: str, intents: list[dict], runs: int, concurrency: int) -> list[Run]:
    gate = asyncio.Semaphore(concurrency)
    async with httpx.AsyncClient(base_url=base_url, timeout=200) as http:

        async def one(intent: dict) -> Run:
            async with gate:
                run = await run_intent(http, intent)
            verdict = judge(run)
            note = "" if verdict["passed"] else f"  {verdict['failures']} {verdict['violations']}"
            print(f"{'pass' if verdict['passed'] else 'FAIL'}  {intent['id']}{note}", flush=True)
            return run

        return await asyncio.gather(*(one(i) for i in intents for _ in range(runs)))


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--base-url", help="a running Twiggy; default: start one with a fresh database")
    p.add_argument("--intents", default="all", help="all, sample, extra, holdout, or ids: 1,5,X03")
    p.add_argument("--runs", type=int, default=1, help="times to run each intent")
    p.add_argument("--concurrency", type=int, default=8)
    p.add_argument("--model", help="model for the server this script starts (default: GENIE_MODEL)")
    p.add_argument("--enforce-hours", action="store_true", help="own server: keep the opening-hours rule on")
    p.add_argument("--no-save", action="store_true", help="print only")
    args = p.parse_args()
    if args.model and args.base_url:
        p.error("--model needs our own server: a running one uses its own GENIE_MODEL")
    if args.model:
        os.environ["GENIE_MODEL"] = args.model
    sys.stdout.reconfigure(encoding="utf-8")

    sample, extra, holdout = dataset.official_intents(), dataset.extra_intents(), dataset.holdout_intents()
    everything = sample + extra + holdout
    sets = {"all": everything, "sample": sample, "extra": extra, "holdout": holdout}
    chosen = sets.get(args.intents)
    if chosen is None:
        wanted = {x.strip().upper() for x in args.intents.split(",")}
        chosen = [i for i in everything if str(i["id"]) in wanted]
    if not chosen:
        p.error("no such intents")

    now = datetime.now(ZoneInfo("Asia/Kolkata"))
    if args.base_url:
        runs = asyncio.run(evaluate(args.base_url.rstrip("/"), chosen, args.runs, args.concurrency))
    else:
        with own_server(args.enforce_hours) as url:
            runs = asyncio.run(evaluate(url, chosen, args.runs, args.concurrency))

    records = [as_record(r) for r in runs]
    parts = {
        "Sample intents": [r for r in records if r["group"] == "sample"],
        "Our own cases": [r for r in records if r["group"] not in ("sample", "held out")],
        "Held out": [r for r in records if r["group"] == "held out"],
    }
    groups = {name: summarise(rs) for name, rs in parts.items() if rs}
    meta = {
        "started": f"{now:%d %b %Y %H:%M} IST",
        "target": args.base_url or "a local server with a fresh database",
        "runs": args.runs,
        "model": next((r["model"] for r in records if r["model"]), "unknown"),
    }
    text = markdown(meta, groups, records)
    print("\n" + text)
    if not args.no_save:
        RESULTS.mkdir(exist_ok=True)
        stem = RESULTS / f"{now:%Y%m%d-%H%M}_{meta['model'].replace('/', '-')}"
        payload = {"meta": meta, "summary": groups, "records": records}
        stem.with_suffix(".json").write_text(
            json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8"
        )
        stem.with_suffix(".md").write_text(f"# Eval run, {meta['started']}\n\n{text}", encoding="utf-8")
        print(f"Saved {stem.name}.json and .md in evals/results/")


if __name__ == "__main__":
    main()
