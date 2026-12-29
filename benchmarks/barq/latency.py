#!/usr/bin/env python3
"""How long barq's and siyaq's hooks make Claude Code wait (#452). Free: no model calls.

Each hook is started the way Claude Code starts it (`python3 <script>`, the event's JSON on stdin),
from this checkout, with this repo as the project and an empty home, `runs` times in a row. The first
run is reported apart: it is the one that builds siyaq's index (a new session in a new project).

    python3 benchmarks/barq/latency.py            # 20 runs per hook
    python3 benchmarks/barq/latency.py --runs 50 --json
"""
from __future__ import annotations

import argparse
import json
import os
import statistics
import subprocess
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent.parent
PLUGINS = REPO / "plugins"
SESSION = "latency-452"

HOOKS = (  # (label, plugin, event, script and arguments inside the plugin, payload)
    ("barq SessionStart", "barq", "SessionStart", ("hooks/session_start.py",), {"source": "startup"}),
    ("barq SubagentStart", "barq", "SubagentStart", ("hooks/subagent_start.py",),
     {"agent_id": "a1b2c3", "agent_type": "Explore"}),
    ("siyaq SessionStart", "siyaq", "SessionStart", ("bin/siyaq", "hook", "session-start"),
     {"source": "startup"}),
    ("siyaq UserPromptSubmit (prompt matching off, the default)", "siyaq", "UserPromptSubmit",
     ("bin/siyaq", "hook", "prompt"), {"prompt": "how do I release a new version of amin?"}),
    ("siyaq PreToolUse on Read", "siyaq", "PreToolUse", ("bin/siyaq", "hook", "tool"),
     {"tool_name": "Read", "tool_input": {"file_path": str(REPO / "plugins/amin/amin/release.py")}}),
)


def _time_once(argv, payload, env):
    start = time.perf_counter()
    res = subprocess.run(argv, input=json.dumps(payload), capture_output=True, text=True, cwd=REPO,
                         env=env, timeout=30)
    elapsed = (time.perf_counter() - start) * 1000
    if res.returncode != 0:
        raise RuntimeError(f"{' '.join(argv)} failed: {res.stderr.strip()[-300:]}")
    return elapsed


def measure(runs=20, hooks=HOOKS):
    """[{hook, first_ms, median_ms, p90_ms, max_ms, runs}] for each hook, timed `runs` times."""
    results = []
    with tempfile.TemporaryDirectory(prefix="barq-latency-") as tmp:
        home = Path(tmp)
        env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(home),
               "CLAUDE_ENV_FILE": str(home / "env.sh")}
        for label, plugin, event, script, payload in hooks:
            argv = ["python3", str(PLUGINS / plugin / script[0]), *script[1:]]
            body = {"session_id": SESSION, "cwd": str(REPO), "hook_event_name": event, **payload}
            times = [_time_once(argv, body, env) for _ in range(max(2, runs))]
            rest = sorted(times[1:])
            results.append({"hook": label, "runs": len(times), "first_ms": times[0],
                            "median_ms": statistics.median(rest),
                            "p90_ms": rest[min(len(rest) - 1, int(0.9 * len(rest)))], "max_ms": max(rest)})
    return results


def markdown(results):
    lines = ["| Hook | First run (ms) | Median (ms) | 90th percentile (ms) | Slowest (ms) |",
             "|---|---|---|---|---|"]
    lines += [f"| {r['hook']} | {r['first_ms']:.0f} | {r['median_ms']:.0f} | {r['p90_ms']:.0f} "
              f"| {r['max_ms']:.0f} |" for r in results]
    return "\n".join(lines) + "\n"


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--runs", type=int, default=20, help="runs per hook (default 20)")
    p.add_argument("--json", action="store_true")
    args = p.parse_args(argv)
    results = measure(args.runs)
    print(json.dumps(results, indent=1) if args.json else markdown(results))


if __name__ == "__main__":
    main()
