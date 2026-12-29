#!/usr/bin/env python3
"""barq on against barq off (#452): does barq save tokens with the same outcome?

Reads results.csv of an agent benchmark folder (benchmarks/agent/bench.py summary writes it) and
compares two arms task by task, with the agent benchmark's own pairing and bootstrap. No model calls.

    python3 benchmarks/barq/compare.py --home ~/nexika-bench/barq-452
    python3 benchmarks/barq/compare.py --home ~/nexika-bench/barq-452 --spent   # USD spent so far

Pass lines, declared before the run (#391, #452):
- tokens: barq's arm uses at least 10% fewer tokens per task (mean over tasks);
- guardrail: the 95% interval of the solve-rate difference is not all below 0, and the interval of
  the regression difference is not all above 0.
"""
from __future__ import annotations

import argparse
import csv
import json
import random
import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "agent"))
from agentbench import summary  # noqa: E402

TOKEN_LINE = 0.10  # the draft pass line: at least 10% fewer tokens per task
TOKEN_COLUMNS = ("input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens")
FLAGS = ("valid", "resolved", "regression")
BOOTSTRAP_SEED = 452
BOOTSTRAP_SAMPLES = 2000


def load(path):
    """results.csv rows with the flags as booleans and `tokens` added, as summary.merge adds it."""
    rows = []
    with open(path, newline="") as fh:
        for row in csv.DictReader(fh):
            for key in FLAGS:
                row[key] = row.get(key) == "True" if row.get(key) != "" else None
            row["tokens"] = sum(float(row.get(k) or 0) for k in TOKEN_COLUMNS)
            rows.append(row)
    return rows


def _saving_ci(off, on):
    """95% bootstrap interval of 1 - mean(on) / mean(off), resampling tasks as pairs."""
    if not off:
        return None, None
    rng = random.Random(BOOTSTRAP_SEED)
    pairs = list(zip(off, on, strict=True))
    values = []
    for _ in range(BOOTSTRAP_SAMPLES):
        sample = rng.choices(pairs, k=len(pairs))
        total_off = sum(a for a, _ in sample)
        values.append(1 - sum(b for _, b in sample) / total_off if total_off else 0.0)
    values.sort()
    return values[int(0.025 * BOOTSTRAP_SAMPLES)], values[int(0.975 * BOOTSTRAP_SAMPLES) - 1]


def _diff(rows, key, on):
    tasks, off_values, on_values = summary.paired(rows, key, on)
    diffs = [b - a for a, b in zip(off_values, on_values, strict=True)]
    return {"off": statistics.fmean(off_values) if tasks else None,
            "on": statistics.fmean(on_values) if tasks else None,
            "diff": statistics.fmean(diffs) if diffs else None,
            "ci": summary.bootstrap_ci(diffs)}


def compare(rows, on="barq", off="A"):
    """Paired comparison of arm `on` with arm `off` (arm A in the agent benchmark's terms)."""
    rows = [{**r, "arm": "A" if r["arm"] == off else r["arm"]} for r in rows if r["arm"] in (on, off)]
    tasks, off_tokens, on_tokens = summary.paired(rows, "tokens", on)
    token_diffs = [b - a for a, b in zip(off_tokens, on_tokens, strict=True)]
    saving = 1 - sum(on_tokens) / sum(off_tokens) if sum(off_tokens) else 0.0
    resolved, regression = _diff(rows, "resolved", on), _diff(rows, "regression", on)
    wins, losses = summary.wins_losses(rows, on)
    holds = not (resolved["ci"][1] is not None and resolved["ci"][1] < 0) and \
        not (regression["ci"][0] is not None and regression["ci"][0] > 0)
    return {
        "on": on, "off": off, "tasks": len(tasks),
        "tokens_off": statistics.fmean(off_tokens) if tasks else None,
        "tokens_on": statistics.fmean(on_tokens) if tasks else None,
        "median_off": statistics.median(off_tokens) if tasks else None,
        "median_on": statistics.median(on_tokens) if tasks else None,
        "token_diff": statistics.fmean(token_diffs) if tasks else None,
        "token_diff_ci": summary.bootstrap_ci(token_diffs),
        "median_diff": statistics.median(token_diffs) if tasks else None,
        "saving": saving, "saving_ci": _saving_ci(off_tokens, on_tokens),
        "resolved": resolved["off"], "resolved_on": resolved["on"], "resolved_ci": resolved["ci"],
        "regression": regression["off"], "regression_on": regression["on"], "regression_ci": regression["ci"],
        "wins": wins, "losses": losses, "sign_p": summary.sign_test(wins, losses),
        "cost": _diff(rows, "cost_usd", on),
        "cost_per_solved_off": summary.cost_per_success(rows, "A"),
        "cost_per_solved_on": summary.cost_per_success(rows, on),
        "tokens_pass": bool(tasks) and saving >= TOKEN_LINE, "guardrail_holds": bool(tasks) and holds,
    }


def spent(home):
    """USD spent by every run in a benchmark folder, earlier attempts included."""
    total = 0.0
    for meta in Path(home).glob("runs/*/**/meta.json"):
        try:
            total += float(json.loads(meta.read_text()).get("cost_usd") or 0)
        except (OSError, ValueError, AttributeError):
            continue
    return total


def _ran_barq(stream):
    for line in stream.read_text(errors="replace").splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if not isinstance(event, dict) or event.get("type") != "assistant":
            continue
        for part in event.get("message", {}).get("content", []):
            command = str(part.get("input", {}).get("command", "")) if part.get("type") == "tool_use" else ""
            if any(word == "barq" or word.endswith("/barq") for word in command.split()):
                return True
    return False


def barq_use(home):
    """{arm: (runs where the agent ran barq, runs)} from each run's stream.jsonl."""
    counts = {}
    for stream in sorted(Path(home).glob("runs/*/stream.jsonl")):
        arm = stream.parent.name.split("__")[-2]  # <owner>__<repo-n>__<arm>__r<n>
        used, runs = counts.get(arm, (0, 0))
        counts[arm] = (used + _ran_barq(stream), runs + 1)
    return counts


def _pct(value):
    return "–" if value is None else f"{value * 100:.0f}%"


def _pts(lo_hi):
    lo, hi = lo_hi
    return "–" if lo is None else f"{lo * 100:+.0f} to {hi * 100:+.0f} pts"


def _pts_diff(on, off):
    return "–" if on is None or off is None else f"{(on - off) * 100:+.0f} pts"


def _k(value, sign=""):
    return "–" if value is None else f"{value / 1000:{sign}.1f}k"


def _usd(value):
    return "–" if value is None else f"${value:.2f}"


def markdown(r):
    lo, hi = r["saving_ci"]
    d_lo, d_hi = r["token_diff_ci"]
    tokens = "passes" if r["tokens_pass"] else "does not pass"
    guard = "holds" if r["guardrail_holds"] else "does not hold"
    p = "" if r["sign_p"] is None else f", sign test p = {r['sign_p']:.2f}"
    on, off = r["on"], r["off"]
    lines = [
        f"Tasks compared: {r['tasks']}. Arms: {off} (barq off) and {on} (barq on).", "",
        f"| Measure | {off} | {on} | {on} − {off} | 95% interval |", "|---|---|---|---|---|",
        f"| Tokens per task, mean | {_k(r['tokens_off'])} | {_k(r['tokens_on'])} "
        f"| {_k(r['token_diff'], '+')} "
        f"| {_k(d_lo, '+')} to {_k(d_hi, '+')} |",
        f"| Tokens per task, median | {_k(r['median_off'])} | {_k(r['median_on'])} "
        f"| {_k(r['median_diff'], '+')} (median of the paired differences) | |",
        f"| Solve rate | {_pct(r['resolved'])} | {_pct(r['resolved_on'])} "
        f"| {_pts_diff(r['resolved_on'], r['resolved'])} | {_pts(r['resolved_ci'])} |",
        f"| Regressions | {_pct(r['regression'])} | {_pct(r['regression_on'])} "
        f"| {_pts_diff(r['regression_on'], r['regression'])} | {_pts(r['regression_ci'])} |",
        f"| Cost per run | {_usd(r['cost']['off'])} | {_usd(r['cost']['on'])} | {_usd(r['cost']['diff'])} "
        f"| {_usd(r['cost']['ci'][0])} to {_usd(r['cost']['ci'][1])} |",
        f"| Cost per solved task | {_usd(r['cost_per_solved_off'])} | {_usd(r['cost_per_solved_on'])} | | |",
        "",
        f"Tasks solved by {on} only: {r['wins']}, by {off} only: {r['losses']}{p}.",
        f"Token saving, 1 − tokens({on}) / tokens({off}): {_pct(r['saving'])} "
        f"(95% interval {_pct(lo)} to {_pct(hi)}).",
        f"Draft pass line, at least {TOKEN_LINE:.0%} fewer tokens per task: {tokens}. Guardrail: {guard}.",
    ]
    return "\n".join(lines) + "\n"


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--home", required=True, help="the agent benchmark folder (AGENTBENCH_HOME)")
    p.add_argument("--on", default="barq", help="the arm with barq (default barq)")
    p.add_argument("--off", default="A", help="the same arm without barq (default A)")
    p.add_argument("--spent", action="store_true", help="print the USD spent so far and stop")
    p.add_argument("--json", action="store_true")
    args = p.parse_args(argv)
    if args.spent:
        print(f"{spent(args.home):.4f}")
        return
    result = compare(load(Path(args.home) / "results.csv"), args.on, args.off)
    result["barq_use"] = barq_use(args.home)
    result["spent"] = spent(args.home)
    if args.json:
        print(json.dumps(result, indent=1, default=str))
        return
    print(markdown(result))
    for arm, (used, runs) in sorted(result["barq_use"].items()):
        print(f"Runs where the agent ran barq, arm {arm}: {used} of {runs}.")
    print(f"Spent on these runs, earlier attempts included: ${result['spent']:.2f}.")


if __name__ == "__main__":
    main()
