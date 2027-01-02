#!/usr/bin/env python3
"""Add failed CI runs to the tabib benchmark (#448): fetch them, then store labelled, redacted excerpts.

    python3 benchmarks/tabib/collect.py fetch github OWNER/REPO NAME --runs 10 --raw DIR
    python3 benchmarks/tabib/collect.py fetch gitlab GROUP/PROJECT NAME --runs 10 --raw DIR
    python3 benchmarks/tabib/collect.py build NAME --raw DIR --labels LABELS.json --license MIT --set unseen

`fetch` takes the newest failed runs that have a failed log, newest first, none chosen by hand, and keeps
the whole logs and the runs in DIR/NAME (not in the repo). It reads with gh (GitHub) and GitLab's public
pages; it never runs anything from a project. Label the runs by hand from DIR/NAME before tabib runs on
them. `build` writes cases/NAME.json with the labels, and logs/NAME/<run>.log: each whole log redacted
with common/secrets.py and cut to an excerpt, kept only when tabib's triage of the excerpt equals its
triage of the whole log.

LABELS.json maps a run id to {"expected": {...}, "label": "...", "uncertain": "..." (optional),
"own_modules": [...] (optional), "github": {...} (optional)}, as described in README.md.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import re
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
# common/secrets.py under its own name: on sys.path it would hide the standard secrets module
_spec = importlib.util.spec_from_file_location("nexika_secrets", REPO / "common" / "secrets.py")
shared_secrets = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(shared_secrets)

MAX_EXCERPT = 20_000      # what shrink aims for: 50 runs share about 0.6 MB of the test's 3.5 MB
MAX_STORED = 200_000      # the most tests/test_tabib_bench.py lets one stored log be
MAX_SHRINK_CALLS = 400    # triage calls one shrink may make
# a line worth keeping with its neighbours: an error, a failed test, a location, a signal
IMPORTANT = re.compile(
    r"error|fail|exception|traceback|panic|assert|✖|✗|×|exit code|exited with|timed? ?out|killed|"
    r"\S+\.\w+:\d+|^\s*at |--- FAIL|FAILED|ERROR|would reformat|warning:|denied|not found|"
    r"cancel|refused|unable|cannot|could not|\bE\s{2,}|^\s*\d+\)\s", re.I)
# a line that names a failure itself: shrink never drops it
NAMES_FAILURE = re.compile(
    r"FAILED|FAIL:|--- FAIL|\bERROR: test_|Error:|error\[|error:|Traceback|panic:|AssertionError|✖|✘|"
    r"would reformat|\bFile \"[^\"]+\", line \d+|"
    r"[\w/.-]+\.(?:py|pyi|js|mjs|cjs|ts|tsx|go|rs|rb|java|kt|c|cc|cpp|h|md|toml|ya?ml|json):\d+")
NOT_A_FAILURE = re.compile(r"\bwarning:|^\s*(?:In file included )?from \S+:\d+[:,]")
TIMESTAMP = re.compile(r"^\d{4}-\d\d-\d\dT[\d:.]+Z\s*|^\d+[EO]\+?\s")  # GitHub's time, GitLab's stream
TRIAGE_FIELDS = ("kind", "detail", "confidence", "failures", "evidence", "signals", "errors")


def sh(argv: list[str], timeout: int = 180) -> str:
    done = subprocess.run(argv, capture_output=True, text=True, errors="replace", timeout=timeout)
    if done.returncode:
        raise RuntimeError(f"{' '.join(argv)}: {done.stderr.strip()[:300]}")
    return done.stdout


def get(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "tabib-benchmark-collector"})
    with urllib.request.urlopen(req, timeout=60) as resp:  # noqa: S310  (fixed https host)
        return resp.read()


# ------------------------------------------------------------------ fetch

def github_runs(repo: str, want: int) -> tuple[list[dict], list[dict]]:
    listed = json.loads(sh(["gh", "run", "list", "-R", repo, "--status", "failure", "-L", str(want * 4),
                            "--json", "databaseId,workflowName,event,headBranch,headSha,createdAt"]))
    runs, skipped = [], []
    for r in listed:
        if len(runs) == want:
            break
        rid = r["databaseId"]
        jobs = json.loads(sh(["gh", "run", "view", str(rid), "-R", repo, "--json", "jobs"]))["jobs"]
        try:
            log = sh(["gh", "run", "view", str(rid), "-R", repo, "--log-failed"], timeout=300)
        except RuntimeError as exc:
            skipped.append({"id": rid, "why": str(exc)[-160:]})
            continue
        for job in jobs:  # what tabib adds for a cancelled or timed-out job (forge.failed_log)
            if job["conclusion"] in ("cancelled", "timed_out", "startup_failure"):
                path = f"repos/{repo}/check-runs/{job['databaseId']}/annotations"
                notes = json.loads(sh(["gh", "api", path]))
                log += "".join(f"\n{job['name']}\tannotation\t{n.get('message', '')}" for n in notes[:10])
        if not jobs or not log.strip():
            skipped.append({"id": rid, "why": "no jobs" if not jobs else "empty failed log"})
            continue
        detail = json.loads(sh(["gh", "api", f"repos/{repo}/actions/runs/{rid}"]))
        same = json.loads(sh(["gh", "run", "list", "-R", repo, "--commit", r["headSha"], "--json",
                              "workflowName,conclusion,databaseId"]))
        runs.append({
            "id": rid, "workflow": r["workflowName"], "event": r["event"], "branch": r["headBranch"],
            "sha": r["headSha"], "created": r["createdAt"],
            "jobs": [{"name": j["name"], "conclusion": j["conclusion"]} for j in jobs],
            "github": {"from_fork": from_fork(detail),
                       "same_commit_passed": any(s["workflowName"] == r["workflowName"]
                                                 and s["conclusion"] == "success" for s in same)},
            "_log": log,
        })
    return runs, skipped


def from_fork(detail: dict) -> bool:
    """Whether a run's head is another repository. Compared with the run's own repository as GitHub names it
    now, not the name it was fetched by: a renamed repository (square/okhttp) is not a fork of itself."""
    head = (detail.get("head_repository") or {}).get("full_name")
    return bool(head and head != (detail.get("repository") or {}).get("full_name"))


GITLAB_FAILED = {"failed"}


def gitlab_runs(project: str, want: int) -> tuple[list[dict], list[dict]]:
    api = f"https://gitlab.com/api/v4/projects/{urllib.request.quote(project, safe='')}"
    pipelines = json.loads(get(f"{api}/pipelines?status=failed&per_page={want * 4}"))
    runs, skipped = [], []
    for p in pipelines:
        if len(runs) == want:
            break
        jobs = json.loads(get(f"{api}/pipelines/{p['id']}/jobs?per_page=100&include_retried=false"))
        parts = []
        try:
            for job in jobs:  # as forge.failed_log reads a GitLab pipeline: job TAB stage TAB line
                if job["status"] in GITLAB_FAILED:
                    trace = get(f"https://gitlab.com/{project}/-/jobs/{job['id']}/raw")
                    parts += [f"{job['name']}\t{job['stage']}\t{line}"
                              for line in trace.decode("utf-8", "replace").splitlines()]
        except urllib.error.HTTPError as exc:  # a job log that is not public
            skipped.append({"id": p["id"], "why": f"a failed job's log: HTTP {exc.code}"})
            continue
        if not parts:
            skipped.append({"id": p["id"], "why": "no failed job with a log"})
            continue
        runs.append({
            "id": p["id"], "provider": "gitlab", "workflow": p.get("source") or "pipeline",
            "event": p.get("source", ""), "branch": p.get("ref", ""), "sha": p.get("sha", ""),
            "created": p.get("created_at", ""),
            "jobs": [{"name": j["name"], "conclusion": "failure" if j["status"] == "failed" else j["status"],
                      "stage": j.get("stage", "")} for j in jobs],
            "_log": "\n".join(parts),
        })
    return runs, skipped


def fetch(args) -> None:
    out = Path(args.raw) / args.name
    out.mkdir(parents=True, exist_ok=True)
    runs, skipped = (github_runs if args.forge == "github" else gitlab_runs)(args.project, args.runs)
    for r in runs:
        (out / f"{r['id']}.log").write_text(r.pop("_log"), encoding="utf-8")
    meta = {"project": args.project, "forge": args.forge, "runs": runs, "skipped": skipped}
    (out / "runs.json").write_text(json.dumps(meta, indent=1) + "\n", encoding="utf-8")
    print(f"{args.name}: {len(runs)} runs, {len(skipped)} skipped -> {out}")


# ------------------------------------------------------------------ build

def cut(log: str, context: int) -> str:
    """Each job's first lines and last lines, and the lines near anything IMPORTANT."""
    lines = log.splitlines()
    keep = set()
    starts = [i for i, line in enumerate(lines)
              if i == 0 or line.split("\t", 1)[0] != lines[i - 1].split("\t", 1)[0]]
    for s in starts:
        keep.update(range(s, min(s + 15, len(lines))))
    ends = starts[1:] + [len(lines)]
    for e in ends:
        keep.update(range(max(0, e - 40), e))
    for i, line in enumerate(lines):
        if IMPORTANT.search(line):
            keep.update(range(max(0, i - context), min(len(lines), i + context + 1)))
    return "\n".join(lines[i] for i in sorted(keep))


def triage_of(bench, case: dict, log: str) -> dict:
    record, _ = bench.diagnose(case, log)
    return {k: record.get(k) for k in TRIAGE_FIELDS}


def excerpt(bench, case: dict, whole: str) -> str:
    """The smallest cut whose triage equals the whole log's, shrunk to MAX_EXCERPT when it is bigger."""
    want = triage_of(bench, case, whole)
    for context in (3, 10, 30, 100):
        text = cut(whole, context)
        if triage_of(bench, case, text) == want:
            break
    else:
        text = whole
    if len(text) > MAX_EXCERPT:
        text = shrink(bench, case, text, want)
    if len(text) > MAX_STORED:
        raise SystemExit(f"run {case['id']}: no excerpt under {MAX_STORED} bytes keeps tabib's triage")
    return text


def names_failure(line: str) -> bool:
    """Whether a line names a failure itself. A compiler warning or an include chain ("In file included
    from x.c:30", "from y.c:27") only places one: a warning that fails a build prints "error:" too."""
    if not NAMES_FAILURE.search(line):
        return False
    text = line_text(line)
    return not (NOT_A_FAILURE.search(text) and not re.search(r"\berror\b|FAIL", text))


def line_text(line: str) -> str:
    """A log line without its job, step and timestamp: the same line from two matrix jobs is the same text."""
    text = line.split("\t", 2)[-1]
    return TIMESTAMP.sub("", text, count=1)


def shrink(bench, case: dict, text: str, want: dict) -> str:
    """Drop blocks of lines, big blocks first, while tabib's triage stays `want`, until under MAX_EXCERPT.

    A line that names a failure, and the two lines after it, is never dropped, so a better parser would
    still find what a person reads there. Of a line that every matrix job repeats, the first copy is kept.
    """
    lines = text.splitlines()
    kept = [True] * len(lines)
    named, seen = set(), set()
    for i, line in enumerate(lines):
        text = line_text(line)
        if names_failure(line) and text not in seen:
            seen.add(text)
            named.update(range(i, i + 3))

    def joined(keep):
        return "\n".join(line for line, k in zip(lines, keep, strict=True) if k)

    size, calls = max(1, len(lines) // 4), 0
    while size >= max(1, len(lines) // 512) and calls < MAX_SHRINK_CALLS:
        for start in range(0, len(lines), size):
            block = [i for i in range(start, min(len(lines), start + size)) if kept[i] and i not in named]
            if not block:
                continue
            trial = kept[:]
            for i in block:
                trial[i] = False
            calls += 1
            if triage_of(bench, case, joined(trial)) == want:
                kept = trial
                if len(joined(kept)) <= MAX_EXCERPT:
                    return joined(kept)
        size //= 2
    return joined(kept)


def build(args) -> None:
    sys.path.insert(0, str(HERE))
    import bench  # noqa: PLC0415

    raw = Path(args.raw) / args.name
    meta = json.loads((raw / "runs.json").read_text(encoding="utf-8"))
    labels = json.loads(Path(args.labels).read_text(encoding="utf-8"))
    logs = HERE / "logs" / args.name
    logs.mkdir(parents=True, exist_ok=True)
    runs = []
    for r in meta["runs"]:
        lab = labels.get(str(r["id"]))
        if not lab:
            raise SystemExit(f"run {r['id']} has no label: every fetched run is labelled, none chosen")
        run = {**r, "log": f"logs/{args.name}/{r['id']}.log", **lab}
        if "github" in r and "github" in lab:
            run["github"] = {**r["github"], **lab["github"]}
        whole = shared_secrets.redact((raw / f"{r['id']}.log").read_text(encoding="utf-8"))
        case = {**run, "project": meta["project"], "set": args.set}
        (logs / f"{r['id']}.log").write_text(excerpt(bench, case, whole), encoding="utf-8")
        runs.append(run)
    project = {"project": meta["project"], "license": args.license, "set": args.set,
               "collected": args.collected or f"the {len(runs)} newest failed runs with a log",
               "source": (f"https://github.com/{meta['project']}" if meta["forge"] == "github"
                          else f"https://gitlab.com/{meta['project']}"),
               "skipped": meta["skipped"], "runs": runs}
    text = json.dumps(project, indent=1, ensure_ascii=False) + "\n"
    (HERE / "cases" / f"{args.name}.json").write_text(text, encoding="utf-8")
    print(f"cases/{args.name}.json: {len(runs)} runs")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("fetch")
    f.add_argument("forge", choices=("github", "gitlab"))
    f.add_argument("project")
    f.add_argument("name")
    f.add_argument("--runs", type=int, default=10)
    f.add_argument("--raw", required=True)
    b = sub.add_parser("build")
    b.add_argument("name")
    b.add_argument("--raw", required=True)
    b.add_argument("--labels", required=True)
    b.add_argument("--license", required=True)
    b.add_argument("--set", default="unseen")
    b.add_argument("--collected", default="")
    args = ap.parse_args(argv)
    (fetch if args.cmd == "fetch" else build)(args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
