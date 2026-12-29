#!/usr/bin/env python3
"""amin benchmark: did this repo's releases follow amin's own rules (#467)?

    python3 benchmarks/amin/bench.py                  the report as Markdown
    python3 benchmarks/amin/bench.py --json           the same as JSON
    python3 benchmarks/amin/bench.py --check          exit 1 if a release or PR the baseline found right is
                                                      now wrong (CI runs this as a test)
    python3 benchmarks/amin/bench.py --save-baseline  record today's results as the baseline

The facts are this repo's history, collected once by collect.py (cases/history.json, cases/triage.json).
Every judgement calls amin's own code on them: the version a release needed (project.next_version, and
project.bump for the whole repo), the project a file belongs to (project.owner_of), the files that need
no note (check._exempt) and a valid note name (fragments.check_name). Nothing is fetched.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
CASES = HERE / "cases"
BASELINE = HERE / "baseline.json"
MIN_RELEASES = 10        # the draft pass line: "over 10 releases"
MIN_PROPOSALS = 20       # triage proposals needed before an acceptance rate means anything
ACCEPTED = 0.8           # the draft pass line: 80% of proposed labels applied unchanged
sys.path.insert(0, str(REPO / "plugins" / "amin"))

from amin import check, fragments  # noqa: E402
from amin import project as proj  # noqa: E402


def load() -> tuple[dict, dict]:
    return (json.loads((CASES / "history.json").read_text(encoding="utf-8")),
            json.loads((CASES / "triage.json").read_text(encoding="utf-8")))


def run(root: Path = REPO) -> dict:
    history, triage = load()
    return score(history, triage, root)


def score(history: dict, triage: dict, root: Path) -> dict:
    """The report: amin's rules applied to the history of the marketplace at root."""
    projects, whole = proj.detect(root), proj.umbrella(root)
    commits = history["commits"]
    tagged: dict[str, list[dict]] = {}
    for r in history["releases"]:
        tagged.setdefault(r["sha"], []).append(r)
    first = min((c["order"] for c in commits if c["sha"] in tagged), default=len(commits))
    return with_pass_line({
        "repo": history["repo"], "collected": history["collected"], "head": history["head"],
        "releases": releases(commits, tagged, projects, whole),
        "notes": notes(commits, tagged, projects, first),
        "triage": triage_result(triage),
        "merged_prs_not_on_main": history.get("merged_prs_not_on_main", [])})


# ---------------------------------------------------------------- versions


def _notes_deleted(commit: dict, p: proj.Project) -> list[str]:
    return [rel for status, rel in commit["files"]
            if status == "D" and rel.rsplit("/", 1)[0] == p.fragments
            and fragments.check_name(rel.rsplit("/", 1)[1]) is None]


def _type(rel: str) -> str:
    return fragments.NAME.match(rel.rsplit("/", 1)[1]).group("type")


def releases(commits: list[dict], tagged: dict[str, list[dict]], projects: list[proj.Project],
             whole: proj.Project | None) -> dict:
    """Each tag: the version amin's rule gives for the notes that release consumed, against the tag."""
    by_name = {p.name: p for p in projects}
    last: dict[str, str] = {}
    rows = []
    for c in commits:
        union: set[str] = set()
        # the plugins first: the whole repo's version follows every note they released
        for r in sorted(tagged.get(c["sha"], []), key=lambda r: r["project"] == getattr(whole, "name", None)):
            p = by_name.get(r["project"])
            if p is not None:
                consumed = _notes_deleted(c, p)
                types = {_type(rel) for rel in consumed}
                union |= types
            else:
                consumed, types = [], set(union)
            previous = last.get(r["project"])
            if previous is None:
                expected, reason, verdict = None, "first release: the version file's version", "first"
            else:
                expected, reason = (proj.next_version(previous, types) if p is not None
                                    else proj.bump(previous, types))
                verdict = "right" if expected == r["version"] else "wrong"
            rows.append({"tag": r["tag"], "project": r["project"], "pr": c["pr"], "date": c["date"][:10],
                         "previous": previous, "version": r["version"], "expected": expected,
                         "reason": reason, "verdict": verdict, "notes": len(consumed), "types": sorted(types),
                         "problems": _problems(r, consumed)})
            last[r["project"]] = r["version"]
    judged = [r for r in rows if r["verdict"] != "first"]
    events = sorted({r["pr"] for r in rows if r["pr"] is not None})
    return {"tags": len(rows), "release_prs": events, "judged": len(judged),
            "right": sum(r["verdict"] == "right" for r in judged),
            "wrong": [r for r in judged if r["verdict"] == "wrong"],
            "first": [r["tag"] for r in rows if r["verdict"] == "first"],
            "first_without_notes": [r["tag"] for r in rows if r["verdict"] == "first" and r["notes"] == 0
                                    and r["project"] != (whole.name if whole else None)],
            "with_problems": [r["tag"] for r in rows if r["problems"]],
            "rows": rows}


def _problems(r: dict, consumed: list[str]) -> list[str]:
    """What the tagged commit and its GitHub Release say that disagrees with the tag."""
    out = []
    if r["version_in_file"] != r["version"]:
        out.append(f"version file says {r['version_in_file']}")
    section = r.get("changelog_section")
    if section is None:
        out.append(f"no CHANGELOG section for {r['version']}")
    else:
        for rel in consumed:
            note = rel.rsplit("/", 1)[1].split(".", 1)[0]
            if note.isdigit() and not re.search(rf"\(#{note}\)", section):
                out.append(f"CHANGELOG section lacks note #{note}")
    release = r.get("github_release")
    if not release:
        out.append("no GitHub Release")
    elif release.get("draft"):
        out.append("GitHub Release is a draft")
    return out


# ---------------------------------------------------------------- change notes


def notes(commits: list[dict], tagged: dict[str, list[dict]], projects: list[proj.Project],
          first: int) -> dict:
    """Every commit on main that changed a plugin, by amin's CI rule: a note, the no-changelog label,
    or a release; else a missing note. Then where every note went: a release, lost, or still pending."""
    pairs, before = [], []
    for c in commits:
        if c["sha"] in tagged:
            continue   # a release consumes notes
        for p, outcome in _outcomes(c, projects):
            row = {"pr": c["pr"], "project": p.name, "sha": c["sha"][:12], "outcome": outcome,
                   "subject": re.sub(r"\s*\(#\d+\)\s*$", "", c["subject"])}
            if outcome == "labelled":
                row["docs_only"] = all(rel.endswith(".md") for _, rel in c["files"]
                                       if proj.owner_of(projects, rel) is p)
            (pairs if c["order"] > first else before).append(row)
    return {"pairs": len(pairs), "prs": len({(r["pr"], r["sha"]) for r in pairs}),
            "with_note": sum(r["outcome"] == "note" for r in pairs),
            "released_in_pr": sum(r["outcome"] == "release" for r in pairs),
            "labelled": [r for r in pairs if r["outcome"] == "labelled"],
            "missing": [r for r in pairs if r["outcome"] == "missing"],
            "before_first_release": {"pairs": len(before),
                                     "missing": [r for r in before if r["outcome"] == "missing"]},
            "direct_pushes": [c["sha"][:12] for c in commits if c["pr"] is None and c["order"] > first],
            "fate": _fates(commits, tagged, projects)}


def _outcomes(c: dict, projects: list[proj.Project]):
    """(project, outcome) for each project the commit changed, as `amin check-fragment` judges a PR."""
    changed = {rel for _, rel in c["files"]}
    added = [rel for status, rel in c["files"] if status == "A"]
    deleted = [rel for status, rel in c["files"] if status == "D"]
    needs: dict[str, proj.Project] = {}
    for rel in sorted(changed):
        owner = proj.owner_of(projects, rel)
        if owner and not check._exempt(rel, owner):
            needs[owner.name] = owner
    for _, p in sorted(needs.items()):
        if any(rel.rsplit("/", 1)[0] == p.fragments and fragments.check_name(rel.rsplit("/", 1)[1]) is None
               for rel in added):
            yield p, "note"
        elif check.SKIP_LABEL in c["labels"]:
            yield p, "labelled"
        elif ((p.changelog in changed or any(v in changed for v in p.version_files))
              and any(rel.rsplit("/", 1)[0] == p.fragments for rel in deleted)):
            yield p, "release"
        else:
            yield p, "missing"


def _fates(commits: list[dict], tagged: dict[str, list[dict]], projects: list[proj.Project]) -> dict:
    folders = {p.fragments: p.name for p in projects}
    released, lost, pending = 0, [], []
    for n, c in enumerate(commits):
        for status, rel in c["files"]:
            folder = rel.rsplit("/", 1)[0]
            if status != "A" or folder not in folders or fragments.check_name(rel.rsplit("/", 1)[1]):
                continue
            gone = next((later for later in commits[n + 1:]
                         if ["D", rel] in later["files"]), None)
            note = {"path": rel, "added_by": c["pr"]}
            if gone is None:
                pending.append(note)
            elif any(r["project"] == folders[folder] for r in tagged.get(gone["sha"], [])):
                released += 1
            else:
                lost.append(note | {"deleted_by": gone["pr"]})
    return {"released": released, "lost": lost, "pending": pending}


# ---------------------------------------------------------------- triage


def triage_result(t: dict) -> dict:
    found = t.get("proposals_found") or 0
    measured = found >= MIN_PROPOSALS and "accepted_unchanged" in t
    out = {"measured": measured, "proposals": found, "needed": MIN_PROPOSALS,
           "accepted_unchanged": t.get("accepted_unchanged") if measured else None,
           "where_we_looked": {k: v for k, v in t.items()
                               if k not in ("proposals_found", "accepted_unchanged")}}
    if not measured:
        out["why"] = (f"{found} triage proposals found (needs {MIN_PROPOSALS}): amin keeps no record of what "
                      f"triage proposed, and {t.get('triage_runs_found', 0)} triage runs were found in "
                      f"{t.get('session_transcripts_searched', 0)} session transcripts")
    return out


def with_pass_line(report: dict) -> dict:
    rel, notes_, tri = report["releases"], report["notes"], report["triage"]
    accepted = tri["accepted_unchanged"]
    report["pass_line"] = {
        "releases_judged": rel["judged"] >= MIN_RELEASES,
        "no_wrong_version": not rel["wrong"],
        "no_missing_note": not notes_["missing"] and not notes_["fate"]["lost"],
        "triage_labels_accepted": None if accepted is None else accepted / tri["proposals"] >= ACCEPTED,
    }
    return report



# ---------------------------------------------------------------- baseline and report


def to_baseline(report: dict) -> dict:
    return {"right_versions": sorted(r["tag"] for r in report["releases"]["rows"] if r["verdict"] == "right"),
            "missing_notes": sorted(_pair(r) for r in report["notes"]["missing"]),
            "lost_notes": sorted(n["path"] for n in report["notes"]["fate"]["lost"])}


def _pair(row: dict) -> str:
    return f"#{row['pr']} {row['project']}" if row["pr"] else f"{row['sha']} {row['project']}"


def regressions(report: dict, baseline: dict) -> list[str]:
    """A version the baseline found right that is now wrong, and a missing or lost note the baseline
    did not have. Facts never change once collected, so either means amin's rules changed."""
    out = []
    right = set(baseline.get("right_versions", []))
    for r in report["releases"]["rows"]:
        if r["tag"] in right and r["verdict"] != "right":
            out.append(f"version: {r['tag']} is {r['version']}, amin's rule now gives {r['expected']} "
                       f"({r['reason']})")
    if not baseline:
        return out
    known = set(baseline.get("missing_notes", []))
    out += [f"note: {_pair(r)} changed the plugin without a note" for r in report["notes"]["missing"]
            if _pair(r) not in known]
    known = set(baseline.get("lost_notes", []))
    out += [f"note: {n['path']} was deleted by #{n['deleted_by']} without a release"
            for n in report["notes"]["fate"]["lost"] if n["path"] not in known]
    return out


def _yes(value) -> str:
    return "not measured" if value is None else ("**pass**" if value else "**fail**")


def markdown(report: dict) -> str:
    rel, nt, tri, line = report["releases"], report["notes"], report["triage"], report["pass_line"]
    fate, before = nt["fate"], nt["before_first_release"]
    out = [f"# amin benchmark ({report['repo']}, collected {report['collected']})", "",
           "## Pass line", "", "| Draft pass line | Result | |", "|---|---|---|",
           f"| Over {MIN_RELEASES} releases | {rel['judged']} versions judged ({rel['tags']} tags, "
           f"{len(rel['release_prs'])} release PRs, {len(rel['first'])} first releases not judged) | "
           f"{_yes(line['releases_judged'])} |",
           f"| No wrong version | {rel['right']}/{rel['judged']} as amin's rule gives, "
           f"{len(rel['wrong'])} wrong | "
           f"{_yes(line['no_wrong_version'])} |",
           f"| No missing change note | {len(nt['missing'])} PR changes without a note, "
           f"{len(fate['lost'])} notes "
           f"lost | {_yes(line['no_missing_note'])} |",
           f"| ≥ {ACCEPTED:.0%} of triage labels accepted unchanged | {tri['proposals']} proposals found | "
           f"{_yes(line['triage_labels_accepted'])} |",
           "", "## Versions", "",
           "| Tag | PR | Previous | Notes | Types | amin's rule | Verdict |", "|---|---|---|---|---|---|---|"]
    for r in rel["rows"]:
        pr = f"#{r['pr']}" if r["pr"] else ""
        out.append(f"| {r['tag']} | {pr} | {r['previous'] or ''} | {r['notes']} | "
                   f"{', '.join(r['types'])} | {r['expected'] or ''} | {r['verdict']} |")
    if rel["with_problems"]:
        out += ["", "Tags whose files or GitHub Release disagree:", ""]
        out += [f"- {r['tag']}: {'; '.join(r['problems'])}" for r in rel["rows"] if r["problems"]]
    if rel["first_without_notes"]:
        out += ["", f"First releases that consumed no note: {', '.join(rel['first_without_notes'])}."]
    out += ["", "## Change notes", "",
            f"After the first release, {nt['prs']} commits on main changed a plugin "
            f"({nt['pairs']} commit and "
            f"plugin pairs): {nt['with_note']} added a note, {nt['released_in_pr']} were releases, "
            f"{len(nt['labelled'])} carried `no-changelog`, {len(nt['missing'])} had none.",
            f"Notes: {fate['released']} released, {len(fate['pending'])} waiting for the next release, "
            f"{len(fate['lost'])} lost (deleted outside a release).",
            f"Before the first release (drafted from history, not judged): {before['pairs']} "
            f"pairs, {len(before['missing'])} without a note."]
    for title, rows in (("Missing", nt["missing"]), ("Labelled `no-changelog`", nt["labelled"])):
        if rows:
            out += ["", f"{title}:", ""]
            out += [f"- {_pair(r)}: {r['subject']}" + ("" if "docs_only" not in r else
                                                       (" (docs only)" if r["docs_only"] else " (**code**)"))
                    for r in rows]
    out += [f"- lost: {n['path']} (added by #{n['added_by']}, deleted by #{n['deleted_by']})"
            for n in fate["lost"]]
    out += [f"- waiting: {n['path']} (#{n['added_by']})" for n in fate["pending"]]
    if nt["direct_pushes"]:
        out += ["", f"Commits on main with no PR after the first release: {', '.join(nt['direct_pushes'])}."]
    out += ["", "## Triage", "",
            tri.get("why") or f"{tri['accepted_unchanged']}/{tri['proposals']} accepted unchanged."]
    return "\n".join(out) + "\n"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--json", action="store_true", help="print the results as JSON")
    ap.add_argument("--check", action="store_true", help="exit 1 if the baseline's right answers changed")
    ap.add_argument("--save-baseline", action="store_true", help="record these results as the baseline")
    args = ap.parse_args(argv)
    report = run()
    if args.save_baseline:
        BASELINE.write_text(json.dumps(to_baseline(report), indent=1) + "\n")
    print(json.dumps(report, indent=1) if args.json else markdown(report), end="")
    if args.check:
        baseline = json.loads(BASELINE.read_text()) if BASELINE.exists() else {}
        lost = regressions(report, baseline)
        if lost:
            print("\namin's rules now disagree with these releases:\n" + "\n".join(lost), file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
