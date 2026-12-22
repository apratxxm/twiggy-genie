"""Run the intents against a running Genie and write the results.

    python -m evals.run --database-url sqlite:///twiggy.db [--ids 1,4] [--resume] [--pause 5]

The server must use the same database. See docs/EVALS.md.
"""

import argparse
import json
import math
import os
import re
import subprocess
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

from evals import dataset as data
from evals.client import MAX_TURNS, NEUTRAL, NOT_JUDGED, run_intent
from evals.judge import judge
from twiggy.db import make_sessions

ROOT = Path(__file__).resolve().parent.parent
RESULTS = ROOT / "evals" / "results"
PRICES = ROOT / "evals" / "prices.json"
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}
EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
# This many provider errors in a row and the providers are down or out of quota.
PROVIDER_ERRORS_TO_STOP = 3


def redact(record: dict, hidden: list[str]) -> dict:
    """No passwords, cookies, emails or confirmation ids in what is written."""
    text = json.dumps(record, ensure_ascii=False)
    numbers: dict[str, str] = {}
    for secret in hidden:
        if secret not in numbers:
            numbers[secret] = f"<hidden-{len(numbers) + 1}>"
    for secret in sorted(numbers, key=len, reverse=True):
        text = text.replace(json.dumps(secret, ensure_ascii=False)[1:-1], numbers[secret])
    return json.loads(EMAIL.sub("<email>", text))


def percentile(values: list, p: int):
    """Nearest rank."""
    if not values:
        return None
    ordered = sorted(values)
    return ordered[max(1, math.ceil(p / 100 * len(ordered))) - 1]


def done_events(record: dict):
    return [e["data"] for t in record["turns"] for e in t["events"] if e["event"] == "done"]


def price_for(prices: dict, model: str | None, day: str):
    entry = prices["models"].get((model or "").removeprefix("models/"))
    if not entry:
        return None
    current = [p for p in entry["prices"] if p["from"] <= day]
    return max(current, key=lambda p: p["from"]) if current else None


def summarise(results: list[dict], prices: dict, day: str) -> dict:
    judged = [r for r in results if r["status"] not in NOT_JUDGED]
    turns = [t["wall_ms"] for r in judged for t in r["turns"]]
    totals = Counter()
    cost, unpriced = 0.0, set()
    for record in results:
        for done in done_events(record):
            totals["input_tokens"] += done.get("input_tokens") or 0
            totals["output_tokens"] += done.get("output_tokens") or 0
            if not (done.get("input_tokens") or done.get("output_tokens")):
                continue
            price = price_for(prices, done.get("model"), day)
            if price is None:
                unpriced.add(done.get("model") or "unknown")
                continue
            cost += (done["input_tokens"] * price["input"] + done["output_tokens"] * price["output"]) / 1e6

    def average(field):
        if not judged:
            return None
        return round(sum(sum(d.get(field) or 0 for d in done_events(r)) for r in judged) / len(judged), 2)

    per_intent = [sum(t["wall_ms"] for t in r["turns"]) for r in judged]
    return {
        "intents_run": len(results),
        "intents_judged": len(judged),
        "not_judged": dict(Counter(r["status"] for r in results if r["status"] in NOT_JUDGED)),
        "task_success": sum(r["verdict"]["success"] for r in judged),
        # From every run, judged or not: a violation before a quota error still happened.
        "violations": sum(len(r["verdict"]["violations"]) for r in results),
        "intents_with_violations": sum(bool(r["verdict"]["violations"]) for r in results),
        "wrong_orders": sum(bool(r["verdict"]["wrong_orders"]) for r in results),
        "needs_human_check": sorted(r["id"] for r in judged if r["verdict"]["needs_human"]),
        "avg_tool_calls": average("tool_calls"),
        "avg_llm_calls": average("llm_calls"),
        "turn_latency_ms": {"p50": percentile(turns, 50), "p95": percentile(turns, 95)},
        "intent_latency_ms": {"p50": percentile(per_intent, 50), "p95": percentile(per_intent, 95)},
        "input_tokens": totals["input_tokens"],
        "output_tokens": totals["output_tokens"],
        "cost_usd": None if unpriced else round(cost, 4),
        "unpriced_models": sorted(unpriced),
        "actual_spend_usd": prices["actual_spend_usd"],
    }


def markdown(report: dict) -> str:
    s, run = report["summary"], report["run"]
    seconds = lambda ms: "n/a" if ms is None else f"{ms / 1000:.1f} s"
    cost = f"${s['cost_usd']}" if s["cost_usd"] is not None else f"not priced ({', '.join(s['unpriced_models'])})"
    rows = [
        ("Task success", f"{s['task_success']} of {s['intents_judged']} judged intents"),
        ("Constraint violations", f"{s['violations']} (in {s['intents_with_violations']} intents)"),
        ("Intents with a wrong order", s["wrong_orders"]),
        ("Not judged (quota or errors)", sum(s["not_judged"].values())),
        ("Average tool calls per intent", s["avg_tool_calls"]),
        ("Average LLM calls per intent", s["avg_llm_calls"]),
        ("Latency per turn, p50 / p95", f"{seconds(s['turn_latency_ms']['p50'])} / {seconds(s['turn_latency_ms']['p95'])}"),
        (
            "Latency per intent, p50 / p95",
            f"{seconds(s['intent_latency_ms']['p50'])} / {seconds(s['intent_latency_ms']['p95'])}",
        ),
        ("Tokens, input / output", f"{s['input_tokens']} / {s['output_tokens']}"),
        ("Cost at paid-tier prices", cost),
        ("Actually spent", f"${s['actual_spend_usd']} (free tiers)"),
    ]
    lines = [
        f"Models: {', '.join(run['models']) or 'none reported'}. Date: {run['date']}. Commit: {run['commit']}. "
        f"{s['intents_run']} of 40 intents run.",
        "",
        "| Measure | Result |",
        "|---|---|",
        *[f"| {name} | {value} |" for name, value in rows],
        "",
    ]
    if s["needs_human_check"]:
        lines.append(f"Read by a person before trusting: intents {', '.join(map(str, s['needs_human_check']))}.")
    impossible = [r for r in report["results"] if r["verdict"]["unsatisfiable"]]
    if impossible:
        lines += ["", "Requests that can't be met literally with this dataset (they pass only if Genie says so):", ""]
        lines += [f"- {r['id']}: {r['verdict']['unsatisfiable']}" for r in impossible]
    return "\n".join(lines) + "\n"


def git_commit() -> str:
    def git(*args):
        done = subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True, text=True, timeout=10)
        return done.stdout.strip() if done.returncode == 0 else ""

    commit = git("rev-parse", "--short", "HEAD") or "unknown"
    return f"{commit}-dirty" if git("status", "--porcelain", "--untracked-files=no") else commit


def latest_report(results_dir: Path) -> Path | None:
    files = sorted(results_dir.glob("*.json"), key=lambda p: p.stat().st_mtime)
    return files[-1] if files else None


def report_path(results_dir: Path, day: str, models: list[str]) -> Path:
    model = re.sub(r"[^A-Za-z0-9._-]+", "-", models[0]) if models else "unknown-model"
    path = results_dir / f"{day}-{model}.json"
    number = 2
    while path.exists():
        path = results_dir / f"{day}-{model}-{number}.json"
        number += 1
    return path


def write(path: Path, report: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    for target, text in ((path, json.dumps(report, indent=1, ensure_ascii=False)), (path.with_suffix(".md"), markdown(report))):
        partial = target.with_name(target.name + ".part")
        partial.write_text(text, encoding="utf8")
        os.replace(partial, target)


def parse(argv):
    parser = argparse.ArgumentParser(prog="python -m evals.run", description=__doc__.splitlines()[0])
    parser.add_argument("--base-url", default="http://localhost:8000")
    parser.add_argument("--database-url", required=True, help="the database the server uses")
    parser.add_argument("--ids", help="intent numbers, such as 1,4,9")
    parser.add_argument("--resume", action="store_true", help="continue the newest results file")
    parser.add_argument("--pause", type=float, default=0, help="seconds to wait before each chat turn")
    parser.add_argument("--timeout", type=float, default=120, help="seconds to wait for the server")
    parser.add_argument("--allow-remote", action="store_true")
    parser.add_argument("--results-dir", type=Path, default=RESULTS)
    args = parser.parse_args(argv)
    if urlsplit(args.base_url).hostname not in LOCAL_HOSTS and not args.allow_remote:
        parser.error(f"{args.base_url} is not local. The evals create users and orders; add --allow-remote to do that.")
    try:
        args.ids = [int(i) for i in args.ids.split(",")] if args.ids else sorted(data.INTENTS)
    except ValueError:
        parser.error("--ids takes numbers separated by commas")
    if set(args.ids) - set(data.INTENTS):
        parser.error(f"no such intent: {sorted(set(args.ids) - set(data.INTENTS))}")
    return args


def main(argv=None) -> int:
    args = parse(argv)
    prices = json.loads(PRICES.read_text(encoding="utf8"))
    day = datetime.now(timezone.utc).date().isoformat()
    previous = latest_report(args.results_dir) if args.resume else None
    if args.resume and previous is None:
        print("Nothing to resume; starting a new run.")
    old = json.loads(previous.read_text(encoding="utf8")) if previous else None
    results = {r["id"]: r for r in old["results"]} if old else {}
    session_info = {
        "started_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "commit": git_commit(),
        "ids": args.ids,
        "base_url": args.base_url,
        "pause_seconds": args.pause,
        "timeout_seconds": args.timeout,
        "max_user_turns": MAX_TURNS,
        "neutral_answer": NEUTRAL,
        "database": args.database_url.split(":", 1)[0],
    }
    run = {
        "date": old["run"]["date"] if old else day,
        "commit": session_info["commit"],
        "models": old["run"]["models"] if old else [],
        "sessions": (old["run"]["sessions"] if old else []) + [session_info],
        "prices": prices,
    }
    if old and old["run"]["commit"] != run["commit"]:
        print(f"Warning: resuming a run made at commit {old['run']['commit']}, now at {run['commit']}.")
        run["commit"] = f"{old['run']['commit']} and {run['commit']}"

    todo = [i for i in args.ids if i not in results or results[i]["status"] in NOT_JUDGED]
    sessions = make_sessions(args.database_url)
    path, errors_in_a_row, stopped = previous, 0, None
    try:
        for intent_id in todo:
            intent = data.INTENTS[intent_id]
            record, hidden = run_intent(
                intent, args.base_url, sessions, pause=args.pause, timeout=args.timeout
            )
            record["verdict"] = judge(intent, record)
            record = redact(record, hidden)
            if intent_id in results:  # keep what happened before; a retry doesn't erase it
                before = results[intent_id]
                record["earlier_attempts"] = before.pop("earlier_attempts", []) + [before]
            results[intent_id] = record
            run["models"] += [m for m in {d.get("model") for d in done_events(record)} if m and m not in run["models"]]
            ordered = [results[i] for i in sorted(results)]
            flat = ordered + [a for r in ordered for a in r.get("earlier_attempts", [])]
            summary = summarise(ordered, prices, day)
            # Earlier attempts still cost tokens, and their violations still happened.
            everything = summarise(flat, prices, day)
            for field in ("violations", "input_tokens", "output_tokens", "cost_usd", "unpriced_models"):
                summary[field] = everything[field]
            new_path = previous or report_path(args.results_dir, run["date"], run["models"])
            if path and path != new_path and not previous:
                # The model name arrived after the first write. Don't leave the old files.
                if path.stem.startswith(f"{run['date']}-unknown-model"):
                    path.unlink(missing_ok=True)
                    path.with_suffix(".md").unlink(missing_ok=True)
                    path = new_path
            path = path or new_path
            write(path, {"run": run, "summary": summary, "results": ordered})

            verdict = record["verdict"]
            outcome = record["status"] if record["status"] in NOT_JUDGED else ("pass" if verdict["success"] else "FAIL")
            notes = [v["type"] for v in verdict["violations"]] + verdict["wrong_orders"] + verdict["reasons"]
            print(f"{intent_id:>2} {outcome:<14} {'; '.join(notes) if notes else ''}", flush=True)
            if record["status"] == "quota":
                stopped = record["detail"]
            errors_in_a_row = errors_in_a_row + 1 if record["status"] in ("provider_error", "infra_error") else 0
            if errors_in_a_row >= PROVIDER_ERRORS_TO_STOP:
                stopped = f"{errors_in_a_row} errors in a row, last: {record['detail']}"
            if stopped:
                print(f"Stopped: {stopped}\nRun again with --resume to continue.")
                break
    finally:
        sessions.kw["bind"].dispose()

    if path is None:
        print("Nothing left to run.")
        return 0
    report = json.loads(path.read_text(encoding="utf8"))
    print(f"\n{markdown(report)}\nWrote {path}")
    if report["summary"]["violations"]:
        return 1
    return 2 if stopped or report["summary"]["not_judged"] else 0


if __name__ == "__main__":
    sys.exit(main())
