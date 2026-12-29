#!/usr/bin/env python3
"""Collect the facts for the amin benchmark (#467) from this repo's own history. Needs git and gh.

    python3 benchmarks/amin/collect.py            writes cases/history.json and cases/triage.json

history.json holds, for every commit on main's first-parent line: its pull request (number and labels,
from gh) and the files it added, deleted or changed. For every tag amin published: the commit, the
version, the GitHub Release, the version in the plugin's plugin.json at that commit and the CHANGELOG
section for that version. Nothing is judged here: bench.py applies amin's rules to these facts offline.

triage.json holds what could be found of amin's triage proposals: amin keeps no log of them, so this
is counts of where we looked (see README.md).
"""
from __future__ import annotations

import datetime
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
CASES = HERE / "cases"
REMOTE_MAIN = "origin/main"
LATE = 120   # seconds: a label put on within two minutes of opening the issue came with it
PR_IN_SUBJECT = re.compile(r"\(#(\d+)\)\s*$")
sys.path.insert(0, str(REPO / "plugins" / "amin"))

from amin import changelog  # noqa: E402
from amin import project as proj  # noqa: E402


def sh(*argv: str) -> str:
    done = subprocess.run(argv, cwd=REPO, capture_output=True, text=True, errors="replace", timeout=300)
    if done.returncode:
        raise RuntimeError(f"{' '.join(argv)}: {done.stderr.strip()[:300]}")
    return done.stdout


def show(sha: str, rel: str) -> str | None:
    try:
        return sh("git", "show", f"{sha}:{rel}")
    except RuntimeError:
        return None


def commits() -> list[dict]:
    """main's first-parent line, oldest first. Squash merges: one commit is one pull request."""
    out = []
    log = sh("git", "log", "--first-parent", "--reverse", "--format=%H%x09%cI%x09%s", REMOTE_MAIN)
    for order, line in enumerate(log.splitlines()):
        sha, date, subject = line.split("\t", 2)
        files = []
        for row in sh("git", "show", "--no-renames", "--name-status", "--format=", sha).splitlines():
            status, path = row.split("\t", 1)
            files.append([status[0], path])
        pr = PR_IN_SUBJECT.search(subject)
        out.append({"order": order, "sha": sha, "date": date, "subject": subject,
                    "pr": int(pr.group(1)) if pr else None, "files": files})
    return out


def pull_requests() -> dict[str, dict]:
    """Merged pull requests by merge commit."""
    rows = json.loads(sh("gh", "pr", "list", "--state", "merged", "--limit", "2000", "--json",
                         "number,title,labels,mergedAt,mergeCommit,baseRefName"))
    return {r["mergeCommit"]["oid"]: {"number": r["number"], "base": r["baseRefName"],
                                      "labels": sorted(lb["name"] for lb in r["labels"])}
            for r in rows if r.get("mergeCommit")}


def releases() -> list[dict]:
    published = {r["tagName"]: r for r in json.loads(sh(
        "gh", "release", "list", "--limit", "1000", "--json", "tagName,isPrerelease,isDraft,publishedAt"))}
    out = []
    projects = proj.detect(REPO) + [proj.umbrella(REPO)]   # the plugins, and the repo released as a whole
    for tag in sh("git", "tag", "--list").split():
        p = next((p for p in projects if tag.startswith(p.tag_prefix())), None)
        if p is None:
            continue
        version = tag[len(p.tag_prefix()):]
        sha = sh("git", "rev-list", "-n", "1", tag).strip()
        version_file = p.version_files[0]
        version_in_file, section = None, None
        with tempfile.TemporaryDirectory() as tmp:   # amin reads them as files: give it the tagged ones
            for rel in (version_file, p.changelog):
                content = show(sha, rel)
                if content is not None:
                    (Path(tmp) / rel).parent.mkdir(parents=True, exist_ok=True)
                    (Path(tmp) / rel).write_text(content, encoding="utf-8")
            version_in_file = p.read_version(Path(tmp), version_file)
            section = changelog.extract(Path(tmp) / p.changelog, version)
        name = p.name
        release = published.get(tag)
        out.append({"tag": tag, "project": name, "version": version, "sha": sha,
                    "version_file": version_file, "version_in_file": version_in_file,
                    "changelog_section": section,
                    "github_release": None if release is None else {
                        "published": release["publishedAt"][:10], "prerelease": release["isPrerelease"],
                        "draft": release["isDraft"]}})
    return sorted(out, key=lambda r: r["tag"])


def history() -> dict:
    prs = pull_requests()
    rows = commits()
    for row in rows:
        pr = prs.get(row["sha"])
        row["labels"] = pr["labels"] if pr else []
        if pr:
            row["pr"] = pr["number"]
    on_main = {r["sha"] for r in rows}
    elsewhere = sorted(p["number"] for sha, p in prs.items() if sha not in on_main)
    return {"repo": "nexika/nexika", "collected": datetime.date.today().isoformat(),
            "head": rows[-1]["sha"], "commits": rows, "releases": releases(),
            "merged_prs_not_on_main": elsewhere}


def triage() -> dict:
    """Where amin's triage proposals could have been kept, and how many were found."""
    home = Path(os.environ.get("NEXIKA_HOME") or Path.home() / ".claude" / "nexika")
    transcripts = list((Path.home() / ".claude" / "projects").glob("**/*.jsonl"))
    runs = 0
    # a skill call, a typed /amin:triage, or the helper run by hand; written so that a transcript
    # quoting this source does not match it
    pattern = re.compile(r'"skill":\s*"amin:triage"|<command-name>/?amin:triage</command-name>|'
                         r'"command":"[^"]*amin triage\b')
    for path in transcripts:
        try:
            runs += len(pattern.findall(path.read_text(encoding="utf-8", errors="replace")))
        except OSError:
            continue
    issues = json.loads(sh("gh", "issue", "list", "--state", "all", "--limit", "2000",
                           "--json", "number,labels"))
    return {"collected": datetime.date.today().isoformat(),
            "amin_log_folder_exists": (home / "amin").exists(),
            "triage_logs_in_repo": sorted(p.relative_to(REPO).as_posix()
                                          for p in REPO.glob("**/*triage*.jsonl")),
            "session_transcripts_searched": len(transcripts),
            "triage_runs_found": runs,
            "proposals_found": 0 if runs == 0 else None,
            "issues_in_repo": len(issues),
            "issues_without_labels": sum(1 for i in issues if not i["labels"]),
            "label_events": label_events()}


def label_events() -> dict:
    """Labels put on issues (not pull requests): at creation (the issue's author chose them) or later,
    and labels taken off. Who proposed a label is not recorded anywhere."""
    rows = sh("gh", "api", "repos/{owner}/{repo}/issues/events?per_page=100", "--paginate", "--jq",
              '.[] | select((.event == "labeled" or .event == "unlabeled") and .issue.pull_request == null)'
              ' | [.event, .created_at, .issue.created_at] | @tsv').splitlines()
    out = {"labeled_at_creation": 0, "labeled_later": 0, "unlabeled": 0}
    for row in rows:
        event, when, created = row.split("\t")
        if event == "unlabeled":
            out["unlabeled"] += 1
        else:
            late = (datetime.datetime.fromisoformat(when.replace("Z", "+00:00"))
                    - datetime.datetime.fromisoformat(created.replace("Z", "+00:00"))).total_seconds() > LATE
            out["labeled_later" if late else "labeled_at_creation"] += 1
    return out

def main() -> int:
    CASES.mkdir(exist_ok=True)
    (CASES / "history.json").write_text(json.dumps(history(), indent=1) + "\n", encoding="utf-8")
    (CASES / "triage.json").write_text(json.dumps(triage(), indent=1) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
