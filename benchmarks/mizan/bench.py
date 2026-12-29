#!/usr/bin/env python3
"""mizan benchmark (#466): replayed offline, how soon a failed CI run shows, and whether the context
warning comes before auto-compact.

    python3 benchmarks/mizan/bench.py                  the report as Markdown
    python3 benchmarks/mizan/bench.py --json           the same as JSON
    python3 benchmarks/mizan/bench.py --check          exit 1 if a case got worse than the baseline
                                                       (CI runs this as a test)
    python3 benchmarks/mizan/bench.py --save-baseline  record today's results as the baseline

Context: each stored session is a timeline of context tokens per reply and its compactions
(cases/context.json, no text). mizan's own context function (snapshot.context_view, with its settings
and none of this machine's Claude Code settings) reads every reply as a share of the way to
auto-compact; a warning is the band turning mid or full. "before" replays mizan 0.4.1's rule (a share
of the window, mid 40 %, full 75 %) for comparison (#471).

CI: each stored case is a real failed run of this repo with the runs, jobs and pull request around it
(cases/ci.json). A session is replayed on that branch: the mod's 15-second tick reads mizan's cache
(forge.cached) and, when it is due, a refresh (forge.refresh) runs with gh answered from the stored runs
as they stood at that moment, landing after the gh calls it made. Nothing is fetched, no command runs
and no model is called.
"""
from __future__ import annotations

import argparse
import contextlib
import datetime
import json
import os
import statistics
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
CASES = HERE / "cases"
BASELINE = HERE / "baseline.json"
sys.path.insert(0, str(REPO / "plugins" / "mizan"))

from mizan import forge, snapshot  # noqa: E402

TICK = 15                  # seconds: the mod reads mizan's status this often (TICK_MS in hooks/register.tsx)
OPEN_BEFORE = 30 * 60      # a replayed session opens on the branch this long before the failed run starts
OPEN_AFTER = 30 * 60       # and gives up this long after the run ended
PASS_LINE_S = 120          # draft pass line (#391): a failed run shows within 2 minutes ...
CONTEXT_NEEDED = 0.9       # ... and a context warning comes before auto-compact in >= 90 % of cases
WARNING = ("mid", "full")  # the band's context turns yellow at mid, red at full (and offers /clear)
IDLE_COMPACT = 10 * 60     # no reply this long before an auto-compact: it came while nobody was working
NO_RUNS_SHA = "0" * 40     # the local commit before the branch's first stored run: no CI of its own
# other thresholds tried on the same sessions, for the maintainer: tuned on what they are scored on
WHAT_IF = ((70, 85), (80, 90), (85, 90), (85, 95))
BEFORE = (40, 75)          # mizan 0.4.1 (#466): mid and full as a share of the window
BUCKET = {"success": "pass", "failure": "fail", "timed_out": "fail", "startup_failure": "fail",
          "cancelled": "cancel", "skipped": "skipping", "neutral": "skipping"}


def iso(t: float) -> str:
    return datetime.datetime.fromtimestamp(t, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def when(stamp) -> float | None:
    return forge._when(stamp) if stamp else None


def load(name: str) -> dict:
    return json.loads((CASES / name).read_text(encoding="utf-8"))


@contextlib.contextmanager
def mizan_home(settings: dict | None = None):
    """mizan's folder (settings and cache) in a temporary folder, put back afterwards."""
    before = os.environ.get("MIZAN_HOME")
    with tempfile.TemporaryDirectory(prefix="mizan-bench-") as tmp:
        os.environ["MIZAN_HOME"] = tmp
        if settings:
            Path(tmp, "config.json").write_text(json.dumps(settings))
        try:
            yield Path(tmp)
        finally:
            if before is None:
                os.environ.pop("MIZAN_HOME", None)
            else:
                os.environ["MIZAN_HOME"] = before


# ------------------------------------------------------------------ context

def _levels(session: dict, rule: str) -> list[tuple[float, float, str, dict]]:
    """(t, tokens, level, context) per reply. after: mizan's own context_view, with no environment and no
    Claude Code settings (the defaults these sessions ran with). before: mizan 0.4.1's share of the window."""
    window = session["window"]
    out = []
    for t, tokens in session["points"]:
        if rule == "before":
            percent = tokens / window * 100
            level = "full" if percent > BEFORE[1] else "mid" if percent >= BEFORE[0] else "fresh"
            out.append((t, tokens, level, {"percent": round(percent), "idle_at": None}))
        else:
            found = snapshot.context_view({"tokens": tokens, "window": window}, env={}, settings=[])
            out.append((t, tokens, found["level"], found))
    return out


def replay_context(session: dict, mid: float | None = None, full: float | None = None,
                   rule: str = "after") -> dict:
    """For each compaction: the level the band showed at the last reply before it, and whether (and how
    long before) it turned mid or full since the compaction before. mid and full override mizan's
    defaults as its settings file would; rule "before" replays mizan 0.4.1 (a share of the window)."""
    settings = {k: v for k, v in (("context_mid", mid), ("context_full", full)) if v is not None}
    window = session["window"]
    with mizan_home(settings):
        levels = _levels(session, rule)
    rows, after = [], float("-inf")
    for index, c in enumerate(session["compactions"]):
        seen = [p for p in levels if after < p[0] < c["t"]]
        after = c["t"]
        warn = next((t for t, _, level, _ in seen if level in WARNING), None)
        red = next((t for t, _, level, _ in seen if level == "full"), None)
        last = seen[-1] if seen else (c["t"], 0, "fresh", {"percent": 0, "idle_at": None})
        idle_at = last[3].get("idle_at")
        rows.append({"id": f"{session['id']}:{index}", "trigger": c["trigger"],
                     "pre_tokens": c["pre_tokens"], "pre_percent": round(c["pre_tokens"] / window * 100, 1),
                     "percent": last[3]["percent"], "level": last[2],
                     "warned": warn is not None, "lead_s": None if warn is None else c["t"] - warn,
                     "full": red is not None, "full_lead_s": None if red is None else c["t"] - red,
                     "idle_s": c["t"] - seen[-1][0] if seen else None,
                     "idle_noted": bool(idle_at) and last[1] >= idle_at,
                     "kind": "idle" if seen and c["t"] - seen[-1][0] >= IDLE_COMPACT else "limit"})
    top = max(levels, key=lambda p: p[1], default=(0, 0, "fresh", {"percent": 0}))
    return {"compactions": rows, "max_percent": top[3]["percent"], "max_level": top[2],
            "warned_ever": any(level in WARNING for _, _, level, _ in levels)}


def what_if(sessions: list[dict], pairs: list[tuple[float, float]]) -> list[dict]:
    """The same sessions with other mid and full thresholds: warnings before auto-compact at the size limit,
    and how many sessions that never compacted would have warned anyway."""
    out = []
    for mid, full in pairs:
        found = [replay_context(s, mid=mid, full=full) for s in sessions]
        rows = [r for f in found for r in f["compactions"] if r["trigger"] == "auto" and r["kind"] == "limit"]
        quiet = [f for f, s in zip(found, sessions, strict=True) if not s["compactions"]]
        out.append({"mid": mid, "full": full, "warned": sum(r["warned"] for r in rows),
                    "compactions": len(rows),
                    "leads_s": sorted(r["lead_s"] for r in rows if r["warned"]),
                    "full_warned": sum(r["full"] for r in rows),
                    "quiet_warned": sum(q["warned_ever"] for q in quiet), "quiet": len(quiet)})
    return out


# ------------------------------------------------------------------ CI

class Clock:
    """forge's time.time(), moved by the replay."""

    def __init__(self, now: float):
        self.now = now

    def time(self) -> float:
        return self.now


class StoredGitHub:
    """gh's answers from the stored runs, as they stood at `self.at` (only what mizan asks)."""

    def __init__(self, case: dict, pushed_here: bool = True):
        self.case, self.pushed_here = case, pushed_here
        self.runs = sorted(case["runs"], key=lambda r: (when(r["createdAt"]), r["databaseId"]))
        self.at, self.calls = 0.0, 0

    def head(self, t: float) -> str:
        """The branch's commit at t: the newest one CI was started for (pushed, so checked out here), or,
        when the failed run was started elsewhere, its commit all along."""
        if not self.pushed_here:
            return next(r["headSha"] for r in self.runs if r["databaseId"] == self.case["id"])
        made = [r for r in self.runs if when(r["createdAt"]) <= t]
        return made[-1]["headSha"] if made else NO_RUNS_SHA

    def pr_open(self, t: float) -> dict | None:
        pr = self.case.get("pr")
        if not pr or when(pr["createdAt"]) > t or (pr.get("closedAt") and when(pr["closedAt"]) <= t):
            return None
        return pr

    def run_at(self, r: dict) -> dict:
        done = self.at >= when(r["updatedAt"])
        going = "in_progress" if when(r.get("startedAt")) and self.at >= when(r["startedAt"]) else "queued"
        keep = ("databaseId", "name", "event", "headSha", "workflowDatabaseId", "createdAt", "startedAt")
        return {**{k: r.get(k) for k in keep}, "url": "", "status": "completed" if done else going,
                "conclusion": r["conclusion"] if done else "", "updatedAt": r["updatedAt"] if done else ""}

    def job_conclusion(self, job: dict) -> str:
        return job["conclusion"] if job.get("completedAt") and self.at >= when(job["completedAt"]) else ""

    def visible(self) -> list[dict]:
        return [self.run_at(r) for r in reversed(self.runs) if when(r["createdAt"]) <= self.at]

    def __call__(self, argv: list[str], cwd: str, accept_codes=(0,)) -> str:
        self.calls += 1
        what = argv[1:3]
        if what == ["pr", "list"]:
            pr = self.pr_open(self.at)
            if "review-requested:@me" in argv or pr is None:
                return "[]"
            return json.dumps([{"number": pr["number"], "author": {"login": "someone"},
                                "headRefName": self.case["branch"], "headRefOid": self.head(self.at),
                                "url": "", "isCrossRepository": False}])
        if what == ["pr", "checks"]:
            return json.dumps(self.checks())
        if what == ["run", "list"]:
            runs = self.visible()
            for arg in argv:
                if arg.startswith("--commit="):
                    runs = [r for r in runs if r["headSha"] == arg.split("=", 1)[1]]
                if arg.startswith("--status="):
                    runs = [r for r in runs if r["status"] == "completed"]
            return json.dumps(runs[:20])
        if what == ["run", "view"]:
            run = next(r for r in self.runs if str(r["databaseId"]) == argv[3])
            return json.dumps({"jobs": [{"name": j["name"], "conclusion": self.job_conclusion(j)}
                                        for j in run["jobs"]]})
        raise AssertionError(f"mizan asked gh something the replay does not know: {argv[:3]}")

    def checks(self) -> list[dict]:
        """`gh pr checks`: the jobs of the newest pull_request run per workflow at the PR's head."""
        head = self.head(self.at)
        runs = forge.newest_per_workflow([r for r in self.visible()
                                          if r["event"] == "pull_request" and r["headSha"] == head])
        out = []
        for shown in runs:
            run = next(r for r in self.runs if r["databaseId"] == shown["databaseId"])
            for job in run["jobs"]:
                done = self.job_conclusion(job)
                out.append({"name": job["name"], "bucket": BUCKET.get(done, "pending") if done else "pending",
                            "link": f"https://github.com/o/r/actions/runs/{run['databaseId']}/job/{job['id']}",
                            "workflow": run["name"], "event": run["event"]})
        return out


@contextlib.contextmanager
def replaying(github: StoredGitHub, clock: Clock, shas: set[str]):
    """forge's gh, clock and git answered by the replay; tabib's triage left out (it is stored after the
    CI result, which shows first). Everything is put back afterwards."""
    patches = {"run_tool": github, "time": clock,
               "on_remote_branch": lambda repo, sha, branch: sha in shas,
               "with_triage": lambda info, ci, before: ci}
    saved = {name: getattr(forge, name) for name in patches}
    for name, value in patches.items():
        setattr(forge, name, value)
    try:
        yield
    finally:
        for name, value in saved.items():
            setattr(forge, name, value)


def failed_jobs(run: dict) -> list[str]:
    return [j["name"] for j in run["jobs"] if j["conclusion"] in forge.FAILED]


def replay_ci(case: dict, gh_seconds: float, pushed_here: bool = True) -> dict:
    """Open a session on the case's branch before its failed run and tick like the mod until mizan shows
    the failure: the seconds from the run's end to the first tick that shows it. pushed_here: the run's
    commit was pushed from this session (the local commit changes as the run starts); else the commit
    was already checked out and the run was started elsewhere (a re-run, a push from another machine)."""
    github = StoredGitHub(case, pushed_here)
    failing = next(r for r in case["runs"] if r["databaseId"] == case["id"])
    finished = when(failing["updatedAt"])
    start = when(failing["createdAt"]) - OPEN_BEFORE
    clock = Clock(start)
    shas = {r["headSha"] for r in case["runs"]}
    row = {"id": case["id"], "branch": case["branch"], "event": case["event"], "pr": bool(case.get("pr")),
           "shown": False, "latency_s": None, "jobs_s": None, "jobs_right": False, "refreshes": 0,
           "seen_running": False}
    wanted = failed_jobs(failing)
    with mizan_home() as home, replaying(github, clock, shas):
        info = {"repo": str(home / "repo"), "branch": case["branch"], "host": "github", "remote": "origin",
                "default": "main"}
        cache = forge.cache_path(info["repo"])
        pending = None   # (when it lands, the cache it writes)
        t = start
        while t <= finished + OPEN_AFTER and row["jobs_s"] is None:
            clock.now = t
            info["head"] = github.head(t)
            if pending and t >= pending[0]:
                forge.save_cache(info["repo"], pending[1])
                pending = None
            view = forge.cached(info)
            ci = view["ci"] or {}
            ours = not ci.get("stale") and ci.get("head") == failing["headSha"]
            row["seen_running"] |= ours and ci.get("state") == "running"
            # this run's failure on the band: a job's failure may show before the whole run has ended
            if ours and ci.get("state") == "failed" and ci.get("run") == case["id"]:
                if not row["shown"]:
                    row.update(shown=True, latency_s=round(t - finished))
                labels = ci.get("failed") or []
                if all(any(label.endswith(job) for label in labels) for job in wanted):
                    row["jobs_s"] = round(t - finished)
            if view["due"] and pending is None:
                # ensure_fresh: a background refresh, answered as gh would have at t, lands after its calls
                before = cache.read_bytes() if cache.exists() else None
                github.at, github.calls = t, 0
                clock.now = t   # the calls themselves take no replay time; their cost is added below
                forge.refresh(dict(info))
                landed = forge.load_cache(info["repo"])
                lands = t + github.calls * gh_seconds
                for entry in [landed.get("prs") or {}, *(landed.get("ci") or {}).values()]:
                    entry["fetched"] = lands
                if before is None:
                    cache.unlink()
                else:
                    cache.write_bytes(before)
                pending = (lands, landed)
                row["refreshes"] += 1
            t += TICK
    row["jobs_right"] = row["jobs_s"] is not None and row["jobs_s"] <= PASS_LINE_S
    return row


# ------------------------------------------------------------------ report

def percentile(values: list[float], share: float) -> float:
    values = sorted(values)
    return values[min(len(values) - 1, int(len(values) * share))] if values else 0


def summarize_context(sessions: list[dict], rule: str) -> dict:
    """Warnings before auto-compact under one rule. The pass line counts the compactions at the size
    limit: one after an hour with no reply came while nobody was there to see a warning (#471)."""
    rows, quiet = [], []
    for session in sessions:
        found = replay_context(session, rule=rule)
        rows += [r for r in found["compactions"] if r["trigger"] == "auto"]
        if not session["compactions"]:
            quiet.append(found)
    limit = [r for r in rows if r["kind"] == "limit"]
    warned = [r for r in limit if r["warned"]]
    return {"compactions": len(rows), "limit": len(limit), "warned": len(warned),
            "warned_all": sum(r["warned"] for r in rows), "full": sum(r["full"] for r in limit),
            "share": round(len(warned) / len(limit), 4) if limit else 0,
            "leads_s": sorted(r["lead_s"] for r in warned),
            "full_leads_s": sorted(r["full_lead_s"] for r in limit if r["full"]),
            "kinds": {kind: {"compactions": sum(r["kind"] == kind for r in rows),
                             "warned": sum(r["kind"] == kind and r["warned"] for r in rows),
                             "idle_noted": sum(r["kind"] == kind and r["idle_noted"] for r in rows)}
                      for kind in ("limit", "idle")},
            "without_compaction": len(quiet),
            "warned_without_compaction": sum(q["warned_ever"] for q in quiet),
            "max_percent_without_compaction": max((q["max_percent"] for q in quiet), default=0),
            "rows": rows}


def run() -> dict:
    context, ci = load("context.json"), load("ci.json")
    after = summarize_context(context["sessions"], "after")
    before = summarize_context(context["sessions"], "before")
    ci_rows = [replay_ci(case, ci["gh_seconds"]) for case in ci["cases"]]
    shown = [r["latency_s"] for r in ci_rows if r["shown"]]
    elsewhere = [replay_ci(case, ci["gh_seconds"], pushed_here=False) for case in ci["cases"]]
    late = [r["latency_s"] for r in elsewhere if r["shown"]]
    for row, other in zip(ci_rows, elsewhere, strict=True):
        row["elsewhere_s"] = other["latency_s"]
    return {
        "context": {"sessions": len(context["sessions"]), **after,
                    "pre_percent": sorted(r["pre_percent"] for r in after["rows"]),
                    "before": {k: v for k, v in before.items() if k != "rows"},
                    "what_if": what_if(context["sessions"], list(WHAT_IF)),
                    "counts": context["counts"], "rule": context["rule"],
                    "window_source": context["window_source"]},
        "ci": {"cases": len(ci_rows), "shown": len(shown), "within": sum(s <= PASS_LINE_S for s in shown),
               "pass_line_s": PASS_LINE_S,
               "median_s": statistics.median(shown) if shown else 0, "p95_s": percentile(shown, 0.95),
               "max_s": max(shown, default=0), "early": sum(s < 0 for s in shown),
               "jobs_right": sum(r["jobs_right"] for r in ci_rows),
               "elsewhere": {"cases": len(elsewhere), "shown": len(late),
                             "within": sum(s <= PASS_LINE_S for s in late),
                             "median_s": statistics.median(late) if late else 0,
                             "max_s": max(late, default=0)},
               "gh_seconds": ci["gh_seconds"], "sessions": ci["sessions"], "rule": ci["rule"],
               "rows": ci_rows},
        "pass_line": {"ci": {"seconds": PASS_LINE_S, "met": bool(ci_rows) and all(
                          r["shown"] and r["latency_s"] <= PASS_LINE_S for r in ci_rows)},
                      "context": {"needed": CONTEXT_NEEDED, "counts": "limit",
                                  "met": bool(after["limit"]) and after["share"] >= CONTEXT_NEEDED}},
        "tokens": 0,
    }


def to_baseline(report: dict) -> dict:
    return {"ci": {str(r["id"]): r["latency_s"] for r in report["ci"]["rows"] if r["shown"]},
            "warned": sorted(r["id"] for r in report["context"]["rows"] if r["warned"])}


def regressions(report: dict, baseline: dict) -> list[str]:
    """A CI case that now shows later than in the baseline (or not at all), and a compaction the baseline
    warned before that now comes unwarned. A case the baseline does not know is new: not held against it."""
    out = []
    before = baseline.get("ci") or {}
    for r in report["ci"]["rows"]:
        old = before.get(str(r["id"]))
        if old is not None and (not r["shown"] or r["latency_s"] > old):
            out.append(f"ci: run {r['id']} shows after {r['latency_s']} s, was {old} s")
    warned = set(baseline.get("warned") or [])
    out += [f"context: {r['id']} no longer warned before auto-compact" for r in report["context"]["rows"]
            if r["id"] in warned and not r["warned"]]
    return out


def pct(part: int, whole: int) -> str:
    return f"{part}/{whole} = {part / whole:.0%}" if whole else "0/0"


def minutes(seconds) -> str:
    return "–" if seconds is None else f"{seconds / 60:.0f} min" if seconds >= 600 else f"{seconds:.0f} s"


def seconds(value) -> str:
    return "never" if value is None else f"{value:+d} s"


def _leads(part: dict) -> str:
    if not part["leads_s"]:
        return "–"
    return (", ".join(minutes(v) for v in part["leads_s"]) + "; "
            + (", ".join(minutes(v) for v in part["full_leads_s"]) or "–"))


def markdown(report: dict) -> str:
    ctx, ci, line = report["context"], report["ci"], report["pass_line"]
    yes = {True: "**met**", False: "**not met**"}
    lines = [f"# mizan benchmark ({ci['cases']} failed CI runs, {ctx['compactions']} auto-compactions)", "",
             "| Draft pass line | Result | |", "|---|---|---|",
             f"| A failed CI run shows within 2 minutes | {pct(ci['within'], ci['cases'])}; median "
             f"{ci['median_s']:.0f} s, p95 {ci['p95_s']:.0f} s, max {ci['max_s']:.0f} s | "
             f"{yes[line['ci']['met']]} |",
             f"| A context warning before auto-compact at the size limit | "
             f"{pct(ctx['warned'], ctx['limit'])} "
             f"(at least {CONTEXT_NEEDED:.0%} needed; mizan 0.4.1: "
             f"{pct(ctx['before']['warned'], ctx['before']['limit'])}) | {yes[line['context']['met']]} |",
             "", "## CI", "",
             f"Replayed on {ci['cases']} real failed runs (gh answered from the stored runs; one gh call "
             f"takes {ci['gh_seconds']} s, measured when collected). Shown before the whole run ended (a "
             f"job failed first and the pull request's checks name it): {ci['early']}. Every failed job "
             f"named within 2 minutes of the run's end: {pct(ci['jobs_right'], ci['cases'])}.", "",
             f"Real sessions: {ci['sessions']['sessions']} in this repo, {ci['sessions']['with_branch']} "
             f"recorded their branch, {ci['sessions']['failures_while_open']} had a failed run on it while "
             f"open ({ci['sessions']['repo_failures_in_period']} failed runs in the whole period).", "",
             f"Started elsewhere (a re-run, or a push from another machine, while this session sat on "
             f"the commit with nothing changing): {pct(ci['elsewhere']['within'], ci['elsewhere']['cases'])} "
             f"within 2 minutes; median {ci['elsewhere']['median_s']:.0f} s, max "
             f"{ci['elsewhere']['max_s']:.0f} s. After {forge.IDLE_AFTER // 60} quiet minutes mizan polls "
             f"{forge.IDLE_FACTOR} times less often, so a short run can start and end between two polls.", "",
             "Times are from the run's end; a negative time means mizan showed it before the run ended.", "",
             "| Run | Event | PR | Seen running | Refreshes | Failure shown | Every failed job named | "
             "Started elsewhere |", "|---|---|---|---|---|---|---|---|"]
    for r in ci["rows"]:
        lines.append(f"| {r['id']} | {r['event']} | {'yes' if r['pr'] else 'no'} | "
                     f"{'yes' if r['seen_running'] else 'no'} | {r['refreshes']} | "
                     f"{seconds(r['latency_s'])} | {seconds(r['jobs_s'])} | {seconds(r['elsewhere_s'])} |")
    before, kinds = ctx["before"], ctx["kinds"]
    lines += ["", "## Context", "",
              f"{ctx['sessions']} sessions, {ctx['compactions']} auto-compactions. Window: "
              f"{ctx['window_source']}", "",
              "| | mizan 0.4.1 (share of the window, mid 40 %, full 75 %) | Now (share of the way to "
              "auto-compact) |", "|---|---|---|",
              f"| Warned before auto-compact at the size limit | "
              f"{pct(before['warned'], before['limit'])} | {pct(ctx['warned'], ctx['limit'])} |",
              f"| Full (red, the /clear offer) before it | {pct(before['full'], before['limit'])} | "
              f"{pct(ctx['full'], ctx['limit'])} |",
              f"| How early (warning; full) | {_leads(before)} | {_leads(ctx)} |",
              f"| After an hour away: warned | "
              f"{pct(before['kinds']['idle']['warned'], kinds['idle']['compactions'])} | "
              f"{pct(kinds['idle']['warned'], kinds['idle']['compactions'])} |",
              f"| After an hour away: the pane named idle compaction at the last reply | – | "
              f"{pct(kinds['idle']['idle_noted'], kinds['idle']['compactions'])} |",
              f"| Sessions that never compacted but warned | "
              f"{pct(before['warned_without_compaction'], before['without_compaction'])} | "
              f"{pct(ctx['warned_without_compaction'], ctx['without_compaction'])} (highest: "
              f"{ctx['max_percent_without_compaction']}% of the way) |", "",
              f"A compaction with no reply in the {IDLE_COMPACT // 60} minutes before it is Claude Code's "
              "idle compaction (about an hour after the last request, from 200,000 tokens): it comes while "
              "nobody is there to read a warning, so it is reported here, not in the pass line.", "",
              "| Compaction | Kind | Tokens before | % of window | Band at last reply | "
              "Warned (mid or full) | How early | Full | How early |",
              "|---|---|---|---|---|---|---|---|---|"]
    for r in ctx["rows"]:
        lines.append(f"| {r['id']} | {r['kind']} | {r['pre_tokens']:,} | {r['pre_percent']}% | "
                     f"{r['level']} {r['percent']}% | "
                     f"{'yes' if r['warned'] else 'no'} | {minutes(r['lead_s'])} | "
                     f"{'yes' if r['full'] else 'no'} | {minutes(r['full_lead_s'])} |")
    lines += ["", "### Other thresholds on the same sessions", "",
              "Tried on the sessions they are scored on, so not a measure of how they would do "
              "elsewhere.", "",
              "| context_mid / context_full | Warned before auto-compact at the limit | Full before it | "
              "How early (median) | Sessions that never compacted but warned |", "|---|---|---|---|---|"]
    for w in ctx["what_if"]:
        lead = statistics.median(w["leads_s"]) if w["leads_s"] else None
        lines.append(f"| {w['mid']}% / {w['full']}% | {pct(w['warned'], w['compactions'])} | "
                     f"{pct(w['full_warned'], w['compactions'])} | {minutes(lead)} | "
                     f"{pct(w['quiet_warned'], w['quiet'])} |")
    return "\n".join(lines) + "\n"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--json", action="store_true", help="print the results as JSON")
    ap.add_argument("--check", action="store_true", help="exit 1 if a case got worse than the baseline")
    ap.add_argument("--save-baseline", action="store_true", help="record these results as the baseline")
    args = ap.parse_args(argv)
    report = run()
    if args.save_baseline:
        BASELINE.write_text(json.dumps(to_baseline(report), indent=1) + "\n")
    print(json.dumps(report, indent=1) if args.json else markdown(report), end="")
    if args.check:
        lost = regressions(report, json.loads(BASELINE.read_text()) if BASELINE.exists() else {})
        if lost:
            print("\nmizan did better on these before:\n" + "\n".join(lost), file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
