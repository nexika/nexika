#!/usr/bin/env python3
"""Claude Code alone against Claude Code with Nexika, on SWE-bench Verified tasks.

  bench.py select                     pick the tasks (writes pilot.json; no model calls)
  bench.py validate --python VENV/python   check every task grades its own gold fix as resolved
  bench.py run --model sonnet         run every task in every arm (paid model calls)
  bench.py grade --python VENV/python grade the diffs with the SWE-bench harness
  bench.py summary                    results.csv and the paired comparison
  bench.py pipeline --model sonnet --python VENV/python
                                      validate, run, grade in batches, deleting each batch's
                                      images after (the images take 4 to 11 GB each)
  bench.py context --model sonnet     the prompt tokens each plugin adds, one plugin at a time

An arm is A (no plugins), B (all of Nexika) or Nexika plugin names joined by "+" (an ablation).

Results go to $AGENTBENCH_HOME (default ~/nexika-bench/<pilot>). See README.md.
"""

import argparse
import json
import os
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from agentbench import dashboard, grade, metrics, runner, summary, tasks  # noqa: E402

REPO = HERE.parent.parent
PILOT = HERE / "pilot.json"
QUOTAS = {tasks.EASY: 6, tasks.MEDIUM: 10, tasks.HARD: 4}
DIFFICULTY = {"easy": tasks.EASY, "medium": tasks.MEDIUM, "hard": tasks.HARD, "very_hard": tasks.VERY_HARD}
_print_lock = threading.Lock()


def say(text):
    with _print_lock:
        print(text, file=sys.stderr, flush=True)


def parse_quotas(text):
    """"easy=15,medium=40,hard=42,very_hard=3" -> {difficulty label: count}."""
    quotas = {}
    for part in text.split(","):
        key, _, count = part.partition("=")
        if key.strip() not in DIFFICULTY or not count.strip().isdigit():
            raise SystemExit(f"bad quota {part!r}: use {', '.join(DIFFICULTY)} with a count")
        quotas[DIFFICULTY[key.strip()]] = int(count)
    return quotas


def home(pilot):
    return Path(os.environ.get("AGENTBENCH_HOME") or Path.home() / "nexika-bench" / pilot["name"])


def load_task_rows(base, ids):
    cache = base / "tasks.json"
    if not cache.exists():
        print("fetching SWE-bench Verified ...", file=sys.stderr)
        tasks.save_tasks(cache, tasks.fetch_rows())
    rows = {r["instance_id"]: r for r in tasks.load_tasks(cache)}
    missing = [i for i in ids if i not in rows]
    if missing:
        raise SystemExit(f"not in the dataset: {', '.join(missing)}")
    return {i: rows[i] for i in ids}


def cmd_select(args):
    rows = tasks.fetch_rows()
    quotas = parse_quotas(args.quotas) if args.quotas else QUOTAS
    picked = tasks.select(rows, quotas, args.seed, args.max_per_repo, args.scarce_first)
    pilot = {
        "name": args.name, "dataset": tasks.DATASET, "seed": args.seed,
        "quotas": quotas, "max_per_repo": args.max_per_repo, "scarce_first": args.scarce_first,
        "instance_ids": [r["instance_id"] for r in picked],
    }
    out = Path(args.out)
    out.write_text(json.dumps(pilot, indent=1) + "\n")
    tasks.save_tasks(home(pilot) / "tasks.json", rows)
    for r in picked:
        print(f"{r['difficulty']:>16}  {r['instance_id']}")
    print(f"wrote {out}")


def _metas(base, from_raw=False):
    """Every run's meta.json and diff.patch. A run whose meta.json is damaged or whose diff.patch is
    missing is skipped and named, so one broken folder never stops the summary. from_raw: the
    numbers are read again from stream.jsonl and diff.patch, with the current metrics."""
    metas, diffs = [], {}
    for meta_path in sorted((base / "runs").glob("*/meta.json")):
        run = meta_path.parent
        try:
            meta = json.loads(meta_path.read_text(errors="replace"))
            key = (meta["instance_id"], meta["arm"], meta["run"])
            diff = (run / "diff.patch").read_text(errors="replace")
            if from_raw:
                lines = (run / "stream.jsonl").read_text(errors="replace").splitlines()
                meta.update(metrics.diff_stats(diff), **metrics.parse_stream(lines))
                meta["valid"], meta["invalid_reason"] = metrics.validity(
                    meta, meta["arm"], runner.arm_plugins(meta["arm"]))
                metrics.mark_diff(meta, (run / "diff.patch").read_bytes())
        except (OSError, ValueError, TypeError, KeyError) as exc:
            say(f"skipped runs/{run.name}: {type(exc).__name__}: {exc}")
            continue
        metas.append(meta)
        diffs[key] = diff
    return metas, diffs


def _grades(base):
    path = base / "grades.json"
    if not path.exists():
        return []
    try:
        graded = json.loads(path.read_text(errors="replace"))
        return [g for g in graded if isinstance(g, dict) and "instance_id" in g]
    except (ValueError, TypeError) as exc:
        say(f"WARNING: {path} is damaged ({exc}); every run is shown as not graded. Run grade again.")
        return []


def parse_arms(text):
    arms = tuple(a.strip() for a in text.split(",") if a.strip())
    for arm in arms:
        try:
            runner.arm_plugins(arm)
        except ValueError as exc:
            raise SystemExit(str(exc)) from None
    return arms


def make_cfg(args):
    sha = runner.git_sha(REPO, args.ref)
    return {
        "model": args.model, "budget": args.budget, "timeout": args.timeout, "nexika_sha": sha,
        "claude_bin": runner.claude_binary(), "claude_version": runner.claude_version(),
        "credentials": str(Path.home() / ".claude" / ".credentials.json"),
        "plugins_dir": str(runner.export_plugins(REPO, sha, runner.scratch())),
    }


MAX_ATTEMPTS = 3


def attempts_made(out_dir) -> int:
    """How many times a run was tried: the earlier attempts kept in attempts/<n>/, and the files of the
    last one (a run that crashed before writing meta.json still leaves its stream)."""
    out = Path(out_dir)
    if not out.is_dir():
        return 0
    kept = out / "attempts"
    earlier = sum(1 for p in kept.iterdir() if p.name.isdigit()) if kept.is_dir() else 0
    return earlier + any(p.is_file() for p in out.iterdir())


def spent(base) -> float:
    """USD of every attempt in this pilot folder: each run's meta.json and those kept in attempts/."""
    total = 0.0
    for path in [*(base / "runs").glob("*/meta.json"), *(base / "runs").glob("*/attempts/*/meta.json")]:
        try:
            total += float(json.loads(path.read_text(errors="replace")).get("cost_usd") or 0)
        except (OSError, ValueError, TypeError, AttributeError):
            continue
    return total


def run_order(order, rows, cfg, base, jobs, max_attempts=MAX_ATTEMPTS, max_total=None):
    """Run every (task, run, arm) without a valid run yet, `jobs` containers at a time. An invalid
    run (an API failure, a crash) is run again, up to `max_attempts` tries in all (#415): after that,
    and when it is marked "retry": false (a diff the grader cannot take), it stays invalid.

    max_total (USD, #395): a run starts only if everything spent in `base`, plus the --budget of
    each run still going and its own, stays within it. Returns True when that cap held a run back."""
    def done(task, run, arm):
        out = base / "runs" / runner.run_name(task, arm, run)
        path = out / "meta.json"
        try:
            meta = json.loads(path.read_text(errors="replace"))
        except (OSError, ValueError):
            meta = None   # none yet, or half written: run again (the old files are kept in attempts/)
        if isinstance(meta, dict) and (bool(meta.get("valid")) or meta.get("retry") is False):
            return True
        tried = attempts_made(out)
        if tried < max_attempts:
            return False
        say(f"gave up on runs/{out.name} after {tried} attempts (raise --max-attempts to try again)")
        if isinstance(meta, dict):
            reason = str(meta.get("invalid_reason") or "invalid")
            meta.update(valid=False, retry=False, invalid_reason=f"{reason}; gave up after {tried} attempts")
            path.write_text(json.dumps(meta, indent=1))
        return True

    todo = [(n, item) for n, item in enumerate(order, 1) if not done(*item)]
    lock = threading.Lock()
    money = {"spent": spent(base) if max_total is not None else 0.0, "running": 0.0, "held": False}

    def reserve():
        if max_total is None:
            return True
        with lock:
            if money["held"] or money["spent"] + money["running"] + cfg["budget"] > max_total:
                if not money["held"]:
                    say(f"total budget: ${money['spent']:.2f} spent of ${max_total:.2f}; no new runs start")
                money["held"] = True
                return False
            money["running"] += cfg["budget"]
            return True

    def settle(meta):
        if max_total is not None:
            with lock:
                money["running"] -= cfg["budget"]
                money["spent"] += float((meta or {}).get("cost_usd") or 0)

    def one(numbered):
        n, (task, run, arm) = numbered
        if not reserve():
            return
        out = base / "runs" / runner.run_name(task, arm, run)
        say(f"[{n}/{len(order)}] {task} arm {arm} run {run}")
        meta = None
        try:
            meta = runner.run_one(rows[task], arm, run, cfg, out)
        except RuntimeError as exc:
            say(f"  {task} {arm}: failed: {exc}")
            return
        finally:
            settle(meta)
        flag = "" if meta["valid"] else f"  INVALID: {meta['invalid_reason']}"
        say(f"  {task} {arm}: {meta['result'] or 'no result'}  ${meta['cost_usd'] or 0:.2f}  "
            f"{meta['wall_s']:.0f}s  {meta['files_changed']} files  tests {meta['test_commands']}  "
            f"{meta['permission_denials']} denials{flag}")

    with ThreadPoolExecutor(max_workers=max(1, jobs)) as pool:
        list(pool.map(one, todo))
    return money["held"]


def cmd_run(args):
    pilot = tasks.load_pilot(args.pilot)
    base = home(pilot)
    ids = args.only or pilot["instance_ids"]
    rows = load_task_rows(base, ids)
    arms = parse_arms(args.arms)
    order = runner.plan(ids, args.runs, pilot["seed"], arms)
    if args.dry_run:
        for task, run, arm in order:
            print(f"{task} arm {arm} run {run}: {runner.image_name(task)}")
        for arm in arms:
            print(f"{arm}: " + " ".join(runner.claude_args(arm, args.model, args.budget)))
        return
    run_order(order, rows, make_cfg(args), base, args.jobs, args.max_attempts, args.max_total)


def cmd_grade(args):
    pilot = tasks.load_pilot(args.pilot)
    grade_all(pilot, home(pilot), args)


def grade_all(pilot, base, args):
    """Grade every kept diff; reports already written are not graded again."""
    metas, diffs = _metas(base)
    groups = grade.predictions(metas, diffs, pilot["name"])
    grades = grade.run(groups, base / "grading", pilot["name"], args.python, args.workers, args.test_timeout)
    out = [{"instance_id": k[0], "arm": k[1], "run": k[2], **v} for k, v in sorted(grades.items())]
    (base / "grades.json").write_text(json.dumps(out, indent=1) + "\n")
    say(f"graded {len(out)} runs; resolved {sum(g['resolved'] for g in out)}")
    missing = [g for g in out if not g["graded"] and diffs[(g["instance_id"], g["arm"], g["run"])].strip()]
    if missing:
        say(f"WARNING: {len(missing)} non-empty diffs have no report (harness error): see grading/logs")


def cmd_validate(args):
    pilot = tasks.load_pilot(args.pilot)
    ids = args.only or pilot["instance_ids"]
    results = grade.validate(ids, home(pilot) / "grading", args.python, args.workers, args.test_timeout)
    bad = [i for i, g in results.items() if not g["resolved"]]
    for instance_id, g in results.items():
        verdict = "ok" if g["resolved"] else "NOT RESOLVED by its own gold patch"
        print(f"{instance_id}: {verdict} (FAIL_TO_PASS {g['f2p_pass']}/{g['f2p_pass'] + g['f2p_fail']}, "
              f"PASS_TO_PASS failures {g['p2p_fail']})")
    if bad:
        raise SystemExit(f"{len(bad)} task(s) cannot be graded reliably: replace them before the run")


def cmd_pipeline(args):
    """validate -> run -> grade, one batch of tasks at a time, then delete the batch's images.
    Tasks whose gold patch does not grade as resolved are skipped and listed in excluded.json."""
    pilot = tasks.load_pilot(args.pilot)
    base = home(pilot)
    ids = args.only or pilot["instance_ids"]
    rows = load_task_rows(base, ids)
    arms = parse_arms(args.arms)
    cfg = make_cfg(args)
    excluded_path = base / "excluded.json"
    excluded = json.loads(excluded_path.read_text()) if excluded_path.exists() else {}
    for start in range(0, len(ids), args.batch):
        batch = [i for i in ids[start:start + args.batch] if i not in excluded]
        say(f"== batch {start // args.batch + 1}: {len(batch)} tasks")
        checked = grade.validate(batch, base / "grading", args.python, args.workers, args.test_timeout)
        for instance_id, g in checked.items():
            if not g["resolved"]:
                excluded[instance_id] = "gold patch not graded resolved"
                say(f"  excluded {instance_id}: its own gold patch does not grade as resolved")
        excluded_path.write_text(json.dumps(excluded, indent=1) + "\n")
        batch = [i for i in batch if i not in excluded]
        held = run_order(runner.plan(batch, args.runs, pilot["seed"], arms), rows, cfg, base, args.jobs,
                         args.max_attempts, args.max_total)
        grade_all(pilot, base, args)
        if not args.keep_images:
            subprocess.run(["docker", "rmi", "-f", *(runner.image_name(i) for i in batch)],
                           capture_output=True)
            subprocess.run(["docker", "image", "prune", "-f"], capture_output=True)
        if held:
            say("stopped: the next runs could cross --max-total")
            break
    cmd_summary(args)


CONTEXT_ARMS = ("A", *runner.metrics.NEXIKA, "B")


def cmd_context(args):
    """One session per arm on the same task, stopped after the model's first reply: the first
    request's size is everything the plugins add before any work."""
    pilot = tasks.load_pilot(args.pilot)
    base = home(pilot)
    task_id = args.task or pilot["instance_ids"][0]
    task = load_task_rows(base, [task_id])[task_id]
    cfg = make_cfg(args)
    results = {}
    for arm in CONTEXT_ARMS:
        out = base / "context" / arm
        meta_path = out / "meta.json"
        if meta_path.exists():
            meta = json.loads(meta_path.read_text())
        else:
            say(f"context: {arm}")
            meta = runner.run_one(task, arm, 1, cfg, out, extra_args=("--max-turns", "1"))
        if not meta["valid"]:
            say(f"  {arm}: INVALID: {meta['invalid_reason']}")
        results[arm] = meta
    text = context_markdown(results, task_id, cfg["model"])
    (base / "context.md").write_text(text)
    print(text)


def context_markdown(results, task_id, model):
    base = results["A"]["first_prompt_tokens"] or 0
    lines = [f"# Prompt tokens each Nexika plugin adds ({model}, task {task_id})", "",
             "Each row is one session with only that plugin, stopped after the first reply. Extra tokens is "
             "the first request's size minus the session without plugins. It is paid on every session.",
             "", "| Plugin | Extra tokens | Hook output (characters) | Hooks run |", "|---|---|---|---|"]
    singles = [a for a in results if a not in ("A", "B")]
    for arm in sorted(singles, key=lambda a: -(results[a]["first_prompt_tokens"] or 0)):
        m = results[arm]
        lines.append(f"| {arm} | {(m['first_prompt_tokens'] or 0) - base:+,} | {m['hook_output_chars']:,} "
                     f"| {m['hook_runs']} |")
    total = sum((results[a]["first_prompt_tokens"] or 0) - base for a in singles)
    lines += ["", f"Without plugins the first request is {base:,} tokens. The plugins one at a time add "
              f"{total:+,} in total."]
    if "B" in results:
        b = (results["B"]["first_prompt_tokens"] or 0) - base
        share = b / base * 100 if base else 0
        lines.append(f"All twelve together add {b:+,} ({share:.0f}% of the first request).")
    return "\n".join(lines) + "\n"


def cmd_summary(args):
    pilot = tasks.load_pilot(args.pilot)
    base = home(pilot)
    metas, _ = _metas(base, from_raw=getattr(args, "from_raw", False))
    grades = {(g["instance_id"], g["arm"], g["run"]): g for g in _grades(base)}
    rows = summary.merge(metas, grades)
    summary.write_csv(rows, base / "results.csv")
    text = summary.markdown(rows, pilot["name"])
    (base / "summary.md").write_text(text)
    print(text)
    print(f"wrote {base / 'results.csv'} and {base / 'summary.md'}")


def bench_root():
    """Where the pilot folders live: the parent of AGENTBENCH_HOME when it is set."""
    env = os.environ.get("AGENTBENCH_HOME")
    return Path(env).parent if env else Path.home() / "nexika-bench"


def write_dashboard(root, out, refresh=None):
    import datetime
    known = {}
    for path in sorted(HERE.glob("pilot*.json")):
        pilot = tasks.load_pilot(path)
        known[pilot["name"]] = (len(pilot.get("instance_ids") or []) or None, pilot.get("note", ""))
    bases = dashboard.find_pilots(root)
    views = [dashboard.pilot_view(base, *known.get(base.name, (None, ""))) for base in bases]
    context = next((rows for base in bases if (rows := dashboard.context_rows(base))), [])
    now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    Path(out).write_text(dashboard.render(views, context, refresh=refresh, now=now))


def cmd_dashboard(args):
    import time
    root = Path(args.root) if args.root else bench_root()
    out = Path(args.out) if args.out else root / "dashboard.html"
    while True:
        write_dashboard(root, out, refresh=args.watch)
        say(f"wrote {out}")
        if not args.watch:
            return
        time.sleep(args.watch)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--pilot", default=str(PILOT), help="pilot file (default: pilot.json here)")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("select", help="pick the tasks with a fixed seed")
    s.add_argument("--name", default="pilot-1")
    s.add_argument("--seed", type=int, default=333)
    s.add_argument("--max-per-repo", type=int, default=4)
    s.add_argument("--quotas", help="e.g. easy=15,medium=40,hard=42,very_hard=3 (default: the pilot's)")
    s.add_argument("--out", default=str(PILOT), help="where to write the task list")
    s.add_argument("--scarce-first", action="store_true", help="fill the rarest difficulty first")
    s.set_defaults(fn=cmd_select)

    def run_options(r, arms=True):
        r.add_argument("--model", required=True, help="the same model for every arm, e.g. sonnet or opus")
        r.add_argument("--budget", type=float, default=5.0, help="max USD per run (default 5)")
        r.add_argument("--timeout", type=int, default=2700, help="max seconds per run (default 2700)")
        r.add_argument("--ref", default="HEAD", help="Nexika commit for the plugins (default HEAD)")
        if arms:
            r.add_argument("--runs", type=int, default=1, help="runs per task per arm (default 1)")
            r.add_argument("--arms", default="A,B", help='e.g. "A,B,itqan,siyaq,haris+barq"')
            r.add_argument("--jobs", type=int, default=1, help="containers at a time (default 1)")
            r.add_argument("--max-attempts", type=int, default=MAX_ATTEMPTS,
                           help=f"tries per run before giving up on it (default {MAX_ATTEMPTS})")
            r.add_argument("--only", nargs="*", help="only these instance ids (any task in Verified)")
            r.add_argument("--max-total", type=float, metavar="USD",
                           help="spend at most this in the pilot folder, every earlier start included")

    def grader_options(g):
        g.add_argument("--python", required=True, help="a python with `pip install swebench`")
        g.add_argument("--workers", type=int, default=4)
        g.add_argument("--test-timeout", type=int, default=1800, help="seconds for a task's tests")

    r = sub.add_parser("run", help="run the tasks in every arm (paid)")
    run_options(r)
    r.add_argument("--dry-run", action="store_true", help="print the plan, run nothing")
    r.set_defaults(fn=cmd_run)

    for name, fn, text in (("validate", cmd_validate, "grade each task's gold patch (no model calls)"),
                           ("grade", cmd_grade, "grade the runs with the SWE-bench harness")):
        g = sub.add_parser(name, help=text + "; needs docker")
        grader_options(g)
        if name == "validate":
            g.add_argument("--only", nargs="*", help="only these instance ids")
        g.set_defaults(fn=fn)

    pl = sub.add_parser("pipeline", help="validate, run and grade in batches, deleting images (paid)")
    run_options(pl)
    grader_options(pl)
    pl.add_argument("--batch", type=int, default=10, help="tasks per batch (default 10)")
    pl.add_argument("--keep-images", action="store_true", help="do not delete each batch's images")
    pl.set_defaults(fn=cmd_pipeline)

    c = sub.add_parser("context", help="prompt tokens each plugin adds (14 short paid sessions)")
    run_options(c, arms=False)
    c.add_argument("--task", help="instance id to measure on (default: the first task)")
    c.set_defaults(fn=cmd_context)

    m = sub.add_parser("summary", help="write results.csv and the paired comparison")
    m.add_argument("--from-raw", action="store_true",
                   help="read each run's numbers again from stream.jsonl and diff.patch")
    m.set_defaults(fn=cmd_summary)

    d = sub.add_parser("dashboard", help="one HTML page with every pilot (live while one runs)")
    d.add_argument("--root", help="folder of the pilot folders (default: ~/nexika-bench)")
    d.add_argument("--out", help="the page to write (default: <root>/dashboard.html)")
    d.add_argument("--watch", type=int, metavar="SECONDS",
                   help="rewrite every N seconds; an open page reloads too")
    d.set_defaults(fn=cmd_dashboard)

    args = p.parse_args(argv)
    args.fn(args)


if __name__ == "__main__":
    main()
