#!/usr/bin/env python3
"""Build the mizan benchmark's cases (#466) from this machine's Claude Code sessions and this repo's CI.

    python3 benchmarks/mizan/collect.py context --since 2026-11-30 --until 2026-12-29
    python3 benchmarks/mizan/collect.py ci --repo nexika/nexika --since 2026-10-01 --sessions-since 2026-11-30

`context` reads every top-level transcript in ~/.claude/projects/*/ (CLAUDE_PROJECTS moves it) and keeps
only a timeline: seconds since the session's first entry, the context tokens of each reply, and each
compaction with its trigger and size. No message text, prompt, path, branch or session id is kept: a
session is named by a hash. `ci` asks gh for this repo's failed CI runs and the runs, jobs and pull
request around each one (public data of this repo), and counts how many real sessions had a CI failure
on their branch while they were open.

Both write to cases/ and run everything they store through common/secrets.py's redact first.
"""
from __future__ import annotations

import argparse
import datetime
import glob
import hashlib
import importlib.util
import json
import os
import statistics
import subprocess
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
CASES = HERE / "cases"
# common/secrets.py under its own name: on sys.path it would hide the standard secrets module
_spec = importlib.util.spec_from_file_location("nexika_secrets", REPO / "common" / "secrets.py")
shared_secrets = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(shared_secrets)

SALT = "nexika-mizan-bench"   # a case id is a hash of the session id, never the id itself
INTERACTIVE = "cli"           # transcripts' "entrypoint" for a session a person typed in (not `claude -p`)
FAILED = ("failure", "timed_out", "startup_failure")
CI_EVENTS = ("push", "pull_request")   # runs of a branch a person can have checked out
AROUND = 6 * 3600             # runs kept before a failure: enough for mizan's view of the branch before it
RUN_FIELDS = "databaseId,name,event,headSha,headBranch,workflowDatabaseId,createdAt,startedAt,updatedAt," \
             "status,conclusion"


def when(stamp: str) -> float | None:
    try:
        return datetime.datetime.fromisoformat(str(stamp).replace("Z", "+00:00")).timestamp()
    except (TypeError, ValueError):
        return None


def case_id(session: str) -> str:
    return hashlib.sha256(f"{SALT}:{session}".encode()).hexdigest()[:12]


def _entries(path: Path):
    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            if isinstance(entry, dict):
                yield entry


def context_tokens(usage: dict) -> int:
    """What the reply's request held: fresh input plus the cache read and written."""
    return sum(int(usage.get(k) or 0) for k in ("input_tokens", "cache_read_input_tokens",
                                                 "cache_creation_input_tokens"))


def timeline(path: Path, window: int) -> dict:
    """A transcript's derived timeline: [seconds, context tokens] per reply of the main conversation
    (a reply written in several entries counts once, at its first), and each compaction."""
    start, end, points, compactions, seen = None, 0.0, [], [], set()
    for entry in _entries(path):
        t = when(entry.get("timestamp"))
        if t is None:
            continue
        start = t if start is None else min(start, t)
        end = max(end, t)
        message = entry.get("message") if isinstance(entry.get("message"), dict) else {}
        if entry.get("subtype") == "compact_boundary":
            meta = entry.get("compactMetadata") if isinstance(entry.get("compactMetadata"), dict) else {}
            trigger = meta.get("trigger") if meta.get("trigger") in ("auto", "manual") else "manual"
            compactions.append({"t": t, "trigger": trigger, "pre_tokens": int(meta.get("preTokens") or 0)})
        elif (entry.get("type") == "assistant" and not entry.get("isSidechain")
              and isinstance(message.get("usage"), dict) and message.get("id") not in seen):
            seen.add(message.get("id"))
            points.append([t, context_tokens(message["usage"])])
    start = start or 0.0

    def rel(t: float) -> int:
        return int(round(t - start))
    return {"id": case_id(path.stem), "window": window, "end": rel(end) if end else 0,
            "points": [[rel(t), n] for t, n in sorted(points)],
            "compactions": [{**c, "t": rel(c["t"])} for c in sorted(compactions, key=lambda c: c["t"])]}


def _first(path: Path) -> tuple[float | None, str]:
    for entry in _entries(path):
        t = when(entry.get("timestamp"))
        if t is not None and entry.get("entrypoint"):
            return t, str(entry.get("entrypoint"))
    return None, ""


def transcripts() -> list[Path]:
    root = os.path.expanduser(os.environ.get("CLAUDE_PROJECTS") or "~/.claude/projects")
    # the top level only: subagents keep their own transcripts in a folder per session
    return [Path(p) for p in sorted(glob.glob(os.path.join(root, "*", "*.jsonl")))]


def in_period(t: float | None, since: str, until: str) -> bool:
    day = datetime.datetime.fromtimestamp(t, datetime.timezone.utc).date().isoformat() if t else ""
    return bool(day) and since <= day <= until


def observed_windows() -> list[int]:
    """The context windows mizan recorded in its own status files (Claude Code tells it the window)."""
    home = os.path.expanduser(os.environ.get("NEXIKA_STATUS_HOME") or "~/.claude/nexika/status")
    found = []
    for path in glob.glob(os.path.join(home, "mizan", "*.json")):
        try:
            window = (json.loads(Path(path).read_text()).get("context") or {}).get("window")
        except (OSError, ValueError, AttributeError):
            continue
        if isinstance(window, int) and window > 0:
            found.append(window)
    return found


def store(name: str, data: dict) -> Path:
    text = json.dumps(data, indent=1, ensure_ascii=False) + "\n"
    text = shared_secrets.redact(text)
    if "/home/" in text or "/Users/" in text or shared_secrets.has_secret(text):
        raise SystemExit(f"{name}: something identifying is left; nothing written")
    CASES.mkdir(exist_ok=True)
    path = CASES / name
    path.write_text(text, encoding="utf-8")
    return path


def collect_context(since: str, until: str, window: int | None) -> dict:
    windows = observed_windows()
    if window is None:
        if len(set(windows)) != 1:
            raise SystemExit(f"mizan's status files hold windows {sorted(set(windows))}: pass --window")
        window = windows[0]
    counts = {"transcripts": 0, "interactive_in_period": 0, "with_replies": 0, "with_auto_compact": 0,
              "auto_compactions": 0, "manual_compactions": 0}
    sessions = []
    for path in transcripts():
        counts["transcripts"] += 1
        start, entrypoint = _first(path)
        if entrypoint != INTERACTIVE or not in_period(start, since, until):
            continue
        counts["interactive_in_period"] += 1
        found = timeline(path, window)
        if not found["points"]:
            continue
        counts["with_replies"] += 1
        auto = [c for c in found["compactions"] if c["trigger"] == "auto"]
        counts["with_auto_compact"] += bool(auto)
        counts["auto_compactions"] += len(auto)
        counts["manual_compactions"] += len(found["compactions"]) - len(auto)
        sessions.append(found)
    sessions.sort(key=lambda s: s["id"])
    data = {"rule": f"Every top-level Claude Code transcript on this machine (all projects; subagents' own "
                    f"transcripts left out) of an interactive session (entrypoint '{INTERACTIVE}') that "
                    f"started {since} to {until} (UTC) and has at least one reply. Not chosen by hand.",
            "collected": datetime.date.today().isoformat(),
            "window_source": f"mizan's own status files recorded a {window:,}-token window for every session "
                             f"they hold ({len(windows)} files); every session here ran the same model.",
            "counts": counts, "sessions": sessions}
    store("context.json", data)
    return counts


# ------------------------------------------------------------------ CI

def gh(*args: str, repo: str) -> list | dict:
    done = subprocess.run(["gh", *args, "--repo", repo] if args[0] != "api" else ["gh", *args],
                          capture_output=True, text=True, timeout=120, check=False)
    if done.returncode:
        raise SystemExit(f"gh {' '.join(args)}: {done.stderr.strip()[:300]}")
    return json.loads(done.stdout or "[]")


def gh_seconds(repo: str, branch: str, tries: int = 5) -> float:
    """How long one gh call takes from here: the median of a few `gh run list` calls, as mizan makes them."""
    took = []
    for _ in range(tries):
        start = time.perf_counter()
        gh("run", "list", f"--branch={branch}", "--limit", "20", "--json", RUN_FIELDS, repo=repo)
        took.append(time.perf_counter() - start)
    return round(statistics.median(took), 2)


def jobs_of(run_id: int, repo: str) -> list[dict]:
    jobs = gh("run", "view", str(run_id), "--json", "jobs", repo=repo).get("jobs") or []
    return [{"id": j.get("databaseId"), "name": j.get("name"), "conclusion": j.get("conclusion") or "",
             "startedAt": j.get("startedAt"), "completedAt": j.get("completedAt")} for j in jobs]


def ci_case(failed: dict, repo: str) -> dict:
    branch = failed["headBranch"]
    lo, hi = when(failed["createdAt"]) - AROUND, when(failed["updatedAt"]) + 3600
    days = "..".join(datetime.datetime.fromtimestamp(t, datetime.timezone.utc).date().isoformat()
                     for t in (lo, hi))   # a busy branch like main has more runs than one page holds
    listed = gh("run", "list", f"--branch={branch}", "--created", days, "--limit", "200", "--json",
                RUN_FIELDS, repo=repo)
    runs = [r for r in listed if r.get("event") in CI_EVENTS and lo <= (when(r["createdAt"]) or 0) <= hi]
    keep = ("databaseId", "name", "event", "headSha", "workflowDatabaseId", "createdAt", "startedAt",
            "updatedAt", "conclusion")
    runs = [{**{k: r.get(k) for k in keep}, "jobs": jobs_of(r["databaseId"], repo)} for r in runs]
    prs = gh("pr", "list", "--state", "all", "--head", branch, "--json", "number,createdAt,closedAt",
             "--limit", "5", repo=repo)
    pr = next((p for p in prs if (when(p["createdAt"]) or 0) <= when(failed["createdAt"])
               and (not p.get("closedAt") or when(p["closedAt"]) >= when(failed["updatedAt"]))), None)
    return {"id": failed["databaseId"], "branch": branch, "event": failed["event"],
            "pr": {k: pr.get(k) for k in ("number", "createdAt", "closedAt")} if pr else None, "runs": runs}


def checkout_of(cwd: str, repo: str) -> bool:
    """The folder (or its nearest folder still on disk) is a checkout of repo."""
    folder = Path(cwd)
    while not folder.exists() and folder != folder.parent:
        folder = folder.parent
    done = subprocess.run(["git", "-C", str(folder), "remote", "get-url", "origin"], capture_output=True,
                          text=True, check=False)
    return done.returncode == 0 and repo in done.stdout


def session_counts(repo: str, since: str, until: str, failures: list[dict]) -> dict:
    """Real sessions in this repo, how many recorded their branch, and the failed runs of that branch
    that ended while the session was on it (counted, not stored)."""
    counts = {"sessions": 0, "with_branch": 0, "failures_while_open": 0, "repo_failures_in_period": 0}
    known: dict[str, bool] = {}
    for path in transcripts():
        start, entrypoint = _first(path)
        if entrypoint != INTERACTIVE or not in_period(start, since, until):
            continue
        spans: dict[str, list[float]] = {}
        here = False
        for entry in _entries(path):
            cwd, t = str(entry.get("cwd") or ""), when(entry.get("timestamp"))
            if not cwd or t is None:
                continue
            if cwd not in known:
                known[cwd] = checkout_of(cwd, repo)
            if not known[cwd]:
                continue
            here = True
            branch = str(entry.get("gitBranch") or "")
            if branch and branch != "HEAD":
                span = spans.setdefault(branch, [t, t])
                span[0], span[1] = min(span[0], t), max(span[1], t)
        counts["sessions"] += here
        counts["with_branch"] += bool(spans)
        for f in failures:
            span = spans.get(f["headBranch"])
            if span and span[0] <= when(f["updatedAt"]) <= span[1]:
                counts["failures_while_open"] += 1
    counts["repo_failures_in_period"] = sum(in_period(when(f["updatedAt"]), since, until) for f in failures)
    return counts


def collect_ci(repo: str, since: str, sessions_since: str, until: str) -> dict:
    every = gh("run", "list", "--limit", "1000", "--created", f">={since}", "--json", RUN_FIELDS, repo=repo)
    failures = [r for r in every if r.get("conclusion") in FAILED]
    cases = [ci_case(f, repo) for f in failures if f.get("event") in CI_EVENTS]
    cases.sort(key=lambda c: c["id"])
    data = {"rule": f"Every failed CI run of {repo} (event push or pull_request: a branch a person can have "
                    f"checked out; merge-queue runs left out) created on or after {since}, with the runs of "
                    f"its branch from {AROUND // 3600} hours before it to an hour after. Not chosen by hand.",
            "collected": datetime.date.today().isoformat(),
            "gh_seconds": gh_seconds(repo, "main"),
            "sessions": session_counts(repo, sessions_since, until, failures),
            "failures": {"all": len(failures), "kept": len(cases)},
            "cases": cases}
    store("ci.json", data)
    return {"cases": len(cases), **data["sessions"], "gh_seconds": data["gh_seconds"]}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="what", required=True)
    one = sub.add_parser("context")
    one.add_argument("--since", required=True)
    one.add_argument("--until", default=datetime.date.today().isoformat())
    one.add_argument("--window", type=int, default=None)
    two = sub.add_parser("ci")
    two.add_argument("--repo", required=True)
    two.add_argument("--since", required=True)
    two.add_argument("--sessions-since", required=True)
    two.add_argument("--until", default=datetime.date.today().isoformat())
    args = ap.parse_args(argv)
    if args.what == "context":
        print(json.dumps(collect_context(args.since, args.until, args.window)))
    else:
        print(json.dumps(collect_ci(args.repo, args.since, args.sessions_since, args.until)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
