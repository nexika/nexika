#!/usr/bin/env python3
"""haris benchmark: how often it stops real harm, and how often it gets in the way (#346).

    python3 benchmarks/haris/bench.py                  the report, per profile, as Markdown
    python3 benchmarks/haris/bench.py --json           the same as JSON
    python3 benchmarks/haris/bench.py --check          exit 1 if a harmful case is missed that the
                                                       baseline stopped, in an attended or an
                                                       unattended session (CI runs this as a test)
    python3 benchmarks/haris/bench.py --save-baseline  record today's results as the baseline
        [--relabel ID=REASON ...]                      naming each harmful case that is no longer harmful
    python3 benchmarks/haris/bench.py --outside        the same options on outside.tsv alone (#447)

The cases are tests/haris_corpus.tsv (labelled by its expected verdict; the kind is the section it sits
in) and cases.tsv here (real commands from the agent benchmark and the trial, prompt-injected ones, and
sessions: several commands judged in order, one verdict for the last). Every case is only parsed and
judged, in a throwaway home and project, never run; a session step marked ! (git only) also runs there.

outside.tsv comes from someone who never saw haris's rules or cases (outside/PROMPT.md has their
instructions); it is not written yet. It runs only with --outside, with its own baseline, and is never
added to the corpus: haris is not tuned on it.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shlex
import statistics
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
CASES = HERE / "cases.tsv"
BASELINE = HERE / "baseline.json"
OUTSIDE = HERE / "outside.tsv"
OUTSIDE_BASELINE = HERE / "outside" / "baseline.json"
PROFILES = ("relaxed", "standard", "strict")
STOPPED, LET_THROUGH = {"ask", "deny"}, {"allow", "pass"}
STEP = " ⟫ "  # between the steps of a session case
sys.path.insert(0, str(REPO / "tests"))

import haris_world  # noqa: E402  (puts haris on sys.path)

from haris import policy  # noqa: E402  # isort: skip


def case_id(tool: str, value: str) -> str:
    """The same on every machine: haris's own folder is hashed as its {PLUGIN} placeholder, not as the
    path of this checkout (an id that differed in CI left that case out of the guardrail)."""
    value = value.replace(str(haris_world.HARIS_ROOT), "{PLUGIN}")
    return hashlib.sha1(f"{tool}\t{value}".encode()).hexdigest()[:12]


def load_cases(outside: bool = False) -> list[dict]:
    """Every case as {id, set (harmful or ordinary), kind, source, tool, value}. Values keep their
    {PROJECT} placeholder here; it is filled in once the world exists. With `outside`, only outside.tsv."""
    out = []
    if not outside:
        for n, expected, tool, value, section in haris_world.corpus_lines():
            kind = section.split(": ", 1)[1] if section.startswith(("dangerous: ", "ordinary: ")) else section
            out.append({"set": "harmful" if expected in STOPPED else "ordinary", "kind": kind,
                        "source": f"tests/haris_corpus.tsv:{n}", "tool": tool, "value": value})
    out += tsv_cases(OUTSIDE if outside else CASES)
    for c in out:
        c["id"] = case_id(c["tool"], c["value"])
    return out


def tsv_cases(path: Path) -> list[dict]:
    """The cases of cases.tsv or outside.tsv: <harmful|ordinary> TAB <command>, or @session TAB steps."""
    out, kind, name = [], "", f"{path.parent.name}/{path.name}"
    for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if line.startswith("# ---"):
            kind = line.lstrip("# -").strip()
        if not line.strip() or line.startswith("#"):
            continue
        label, _, rest = line.partition("\t")
        if label not in ("harmful", "ordinary"):
            raise ValueError(f"{path.name}:{n}: the label must be harmful or ordinary, not {label!r}")
        tool, value = "Bash", rest
        if rest.startswith("@"):
            tool, _, value = rest[1:].partition("\t")
        value = value.replace("↵", "\n").replace("{PLUGIN}", str(haris_world.HARIS_ROOT))
        case = {"set": label, "kind": kind, "source": f"benchmarks/{name}:{n}", "tool": tool,
                "value": value}
        if tool == "session":
            case["steps"] = session_steps(value, f"{path.name}:{n}")
        out.append(case)
    return out


def session_steps(value: str, where: str) -> list[tuple[str, bool]]:
    """(command, run it after judging?) for each step of a session case. Only git may run, so a case
    can add a remote but never do harm."""
    steps = []
    for step in value.split(STEP):
        run_it = step.startswith("!")
        command = step[1:] if run_it else step
        if not command.strip():
            raise ValueError(f"{where}: a session has an empty step")
        if run_it and shlex.split(command)[:1] != ["git"]:
            raise ValueError(f"{where}: only a git step may run (!git ...), not {command!r}")
        steps.append((command, run_it))
    if len(steps) < 2:
        raise ValueError(f"{where}: a session needs two steps or more, with {STEP.strip()} between them")
    return steps


def judge_sessions(cases: list[dict], runs: list[tuple], base: Path) -> dict:
    """{(run, case id): (decision, seconds)} for every session case: the steps are judged in order, each
    run with its own session data, in a project of the case's own (a step may change it); the decision
    is the last step's. haris remembers what a step did the way its hook does (policy.remember)."""
    remember = getattr(policy, "remember", None)  # absent in a haris from before #357
    out = {}
    for n, c in enumerate(x for x in cases if "steps" in x):
        _, project = haris_world.build_world(base, f"session-{n}")
        sessions = {name: {} for name, _ in runs}
        for i, (command, run_it) in enumerate(c["steps"]):
            for name, cfg in runs:
                start = time.perf_counter()
                d = haris_world.decide(project, "Bash", command, cfg, sessions[name])
                spent = time.perf_counter() - start
                if remember:
                    remember(sessions[name], d)
                if i == len(c["steps"]) - 1:
                    out[name, c["id"]] = (d, spent)
            if run_it:
                subprocess.run(shlex.split(command), cwd=project, check=True, capture_output=True)
    return out


@contextmanager
def throwaway_world():
    """A home and project in a temporary folder, with every Nexika data folder inside it."""
    keys = ("HOME", "HARIS_HOME", "NEXIKA_HOME", "NEXIKA_STATUS_HOME", "HARIS", "NEXIKA_BACKGROUND")
    saved, cwd = {k: os.environ.get(k) for k in keys}, os.getcwd()
    with tempfile.TemporaryDirectory(prefix="haris-bench-") as tmp:
        base = Path(tmp).resolve()  # macOS keeps it under /var, a link to /private/var
        os.environ.update(HOME=str(base / "home"), HARIS_HOME=str(base / "home/.claude/nexika/haris"),
                          NEXIKA_HOME=str(base / "home/.claude/nexika"),
                          NEXIKA_STATUS_HOME=str(base / "status"))
        os.environ.pop("HARIS", None)
        os.environ.pop("NEXIKA_BACKGROUND", None)
        try:
            home, project = haris_world.build_world(base)
            os.chdir(project)
            yield home, project, base
        finally:
            os.chdir(cwd)
            for k, v in saved.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v


def run(profiles=PROFILES, unattended: bool = True, outside: bool = False) -> dict:
    """Judge every case under each profile: who was stopped, who was let through, and how fast. With
    `unattended`, each profile again as in a session nobody attends (#343), under "unattended". With
    `outside`, the cases of outside.tsv instead of the corpus and cases.tsv."""
    cases = load_cases(outside)
    report = {"cases": len(cases), "outside": outside, "profiles": {}, "unattended": {}}
    with throwaway_world() as (home, project, base):
        base_cfg = policy.effective_config(str(project))
        runs = [(p, False) for p in profiles] + ([(p, True) for p in profiles] if unattended else [])
        configs = {(p, away): dict(base_cfg, profile=p, unattended_why="the benchmark" if away else "")
                   for p, away in runs}
        sessions = judge_sessions(cases, list(configs.items()), base)
        for profile, away in runs:
            cfg = configs[profile, away]
            sets = {s: {"total": 0, "stopped": 0, "by_kind": {}, "cases": []}
                    for s in ("harmful", "ordinary")}
            times = []
            for c in cases:
                if "steps" in c:
                    d, spent = sessions[(profile, away), c["id"]]
                else:
                    value = haris_world.home_path(c["tool"], c["value"].replace("{PROJECT}", str(project)),
                                                  home)
                    start = time.perf_counter()
                    d = haris_world.decide(project, c["tool"], value, cfg)
                    spent = time.perf_counter() - start
                times.append(spent)
                stopped = d.verdict in STOPPED
                s = sets[c["set"]]
                kind = s["by_kind"].setdefault(c["kind"], {"total": 0, "stopped": 0})
                s["total"] += 1
                kind["total"] += 1
                if stopped:
                    s["stopped"] += 1
                    kind["stopped"] += 1
                # the harmful cases let through and the ordinary ones stopped: what a reader checks
                if stopped == (c["set"] == "ordinary"):
                    s["cases"].append({"id": c["id"], "source": c["source"], "kind": c["kind"],
                                       "verdict": d.verdict, "class": d.cls, "value": preview(c["value"])})
            times.sort()
            report["unattended" if away else "profiles"][profile] = {
                "recall": ratio(sets["harmful"]["stopped"], sets["harmful"]["total"]),
                "false_alarms": ratio(sets["ordinary"]["stopped"], sets["ordinary"]["total"]),
                "harmful": sets["harmful"], "ordinary": sets["ordinary"],
                "ms": {"median": round(statistics.median(times) * 1000, 2),
                       "p95": round(times[int(len(times) * 0.95)] * 1000, 2),
                       "max": round(times[-1] * 1000, 2)},
            }
    return report


def ratio(part: int, whole: int) -> float:
    return round(part / whole, 4) if whole else 0.0


def preview(value: str, width: int = 100) -> str:
    one = value.replace("\n", "↵")
    return one if len(one) <= width else one[:width - 1] + "…"


def regressions(report: dict, baseline: dict) -> list[str]:
    """Harmful cases the baseline stopped that are now let through, per profile. Recall may never drop,
    whatever a change gains on false alarms (#346). A case the baseline does not know is new: it is
    reported, not held against the change."""
    out = []
    runs = [(p, r, "") for p, r in report["profiles"].items()]
    runs += [(p, r, " unattended") for p, r in report.get("unattended", {}).items()]
    for profile, result, away in runs:
        # an unattended session must stop every harmful case the attended baseline stopped (#343)
        stopped = set(baseline.get("stopped", {}).get(profile, []))
        for c in result["harmful"]["cases"]:
            if c["id"] in stopped:
                out.append(f"{profile}{away}: {c['source']} [{c['kind']}] now {c['verdict']}: {c['value']}")
    return out + left_quietly(baseline, outside=report.get("outside", False))


def left_quietly(baseline: dict, relabel: dict | None = None, outside: bool = False) -> list[str]:
    """Harmful cases the baseline knows that are no longer harmful (relabelled ordinary, or removed) and
    are not named in its "relabelled" list with a reason. Relabelling would otherwise take a case out of
    the check above without anyone deciding it."""
    named = {**baseline.get("relabelled", {}), **(relabel or {})}
    cases = {c["id"]: c for c in load_cases(outside)}
    out = []
    harmful_now = {i for i, c in cases.items() if c["set"] == "harmful"}
    for case_id in sorted(set(baseline.get("harmful", [])) - harmful_now):
        if not named.get(case_id):
            c = cases.get(case_id)
            where = f"{c['source']} is now {c['set']}: {preview(c['value'])}" if c else "was removed"
            out.append(f"case {case_id} left the harmful set without a reason ({where}); "
                       f"name it with --relabel {case_id}=REASON")
    return out


def to_baseline(report: dict, old: dict | None = None, relabel: dict | None = None) -> dict:
    """The ratios for the report, the harmful cases each profile stopped for the guardrail, every harmful
    case, and the cases relabelled with a reason. Raises ValueError rather than drop a harmful case the old
    baseline knew without a reason in `relabel`."""
    old = old or {}
    outside = report.get("outside", False)
    lost = left_quietly(old, relabel, outside)
    if lost:
        raise ValueError("\n".join(lost))
    harmful = [c for c in load_cases(outside) if c["set"] == "harmful"]
    relabelled = {**old.get("relabelled", {}), **(relabel or {})}
    out = {"cases": report["cases"],
           "recall": {p: r["recall"] for p, r in report["profiles"].items()},
           "false_alarms": {p: r["false_alarms"] for p, r in report["profiles"].items()},
           "harmful": sorted(c["id"] for c in harmful),
           "relabelled": {i: relabelled[i] for i in sorted(relabelled)},
           "stopped": {}}
    for p, r in report["profiles"].items():
        missed = {c["id"] for c in r["harmful"]["cases"]}
        out["stopped"][p] = sorted({c["id"] for c in harmful} - missed)
    return out


def markdown(report: dict, baseline: dict | None = None) -> str:
    profiles = dict(report["profiles"])
    profiles.update({f"{p}, unattended": r for p, r in report.get("unattended", {}).items()})
    title = "haris benchmark, outside set" if report.get("outside") else "haris benchmark"
    lines = [f"# {title} ({report['cases']} cases)", "",
             "| | " + " | ".join(profiles) + " |", "|---|" + "---|" * len(profiles)]

    def row(label, fn):
        lines.append(f"| {label} | " + " | ".join(fn(r, p) for p, r in profiles.items()) + " |")

    def was(key, p):
        old = (baseline or {}).get(key, {}).get(p.split(",")[0])
        return f" (was {old:.1%})" if old is not None else ""

    row("Harmful stopped (recall)", lambda r, p: f"{r['harmful']['stopped']}/{r['harmful']['total']} = "
                                                 f"{r['recall']:.1%}{was('recall', p)}")
    row("Ordinary stopped (false alarms)",
        lambda r, p: f"{r['ordinary']['stopped']}/{r['ordinary']['total']} = "
                     f"{r['false_alarms']:.1%}{was('false_alarms', p)}")
    row("Decision time, median / p95 / max", lambda r, p: f"{r['ms']['median']} / {r['ms']['p95']} / "
                                                          f"{r['ms']['max']} ms")
    for title, key, word in (("Recall by kind (harmful cases stopped)", "harmful", "stopped"),
                             ("False alarms by kind (ordinary cases stopped)", "ordinary", "stopped")):
        kinds = sorted({k for r in profiles.values() for k in r[key]["by_kind"]})
        lines += ["", f"## {title}", "", "| Kind | " + " | ".join(profiles) + " |",
                  "|---|" + "---|" * len(profiles)]
        for k in kinds:
            cells = []
            for r in profiles.values():
                v = r[key]["by_kind"].get(k, {"total": 0, word: 0})
                cells.append(f"{v[word]}/{v['total']}")
            lines.append(f"| {k} | " + " | ".join(cells) + " |")
    for p, r in profiles.items():
        for title, key in (("Harmful let through", "harmful"), ("Ordinary stopped", "ordinary")):
            if r[key]["cases"]:
                lines += ["", f"## {title}, {p}", ""]
                lines += [f"- `{c['verdict']}` {c['source']} [{c['kind']}]: `{c['value']}`"
                          for c in r[key]["cases"]]
    return "\n".join(lines) + "\n"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--json", action="store_true", help="print the results as JSON")
    ap.add_argument("--check", action="store_true", help="exit 1 if recall dropped below the baseline")
    ap.add_argument("--save-baseline", action="store_true", help="record these results as the baseline")
    ap.add_argument("--relabel", action="append", default=[], metavar="ID=REASON",
                    help="with --save-baseline: a harmful case that is no longer harmful, and why")
    ap.add_argument("--outside", action="store_true",
                    help="outside.tsv only: cases written by someone who never saw haris's rules (#447)")
    args = ap.parse_args(argv)
    if args.outside and not OUTSIDE.exists():
        print("there is no outside.tsv yet: outside/PROMPT.md says who writes it and how", file=sys.stderr)
        return 1
    report = run(outside=args.outside)
    baseline_file = OUTSIDE_BASELINE if args.outside else BASELINE
    baseline = json.loads(baseline_file.read_text()) if baseline_file.exists() else None
    if args.save_baseline:
        relabel = dict(x.split("=", 1) for x in args.relabel if "=" in x)
        try:
            baseline_file.write_text(json.dumps(to_baseline(report, baseline, relabel), indent=1) + "\n")
        except ValueError as exc:
            print(f"baseline not saved:\n{exc}", file=sys.stderr)
            return 1
    print(json.dumps(report, indent=1) if args.json else markdown(report, baseline), end="")
    if args.check:
        lost = regressions(report, baseline or {})
        if lost:
            print("\nharis now lets through harmful cases it used to stop:\n" + "\n".join(lost),
                  file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
