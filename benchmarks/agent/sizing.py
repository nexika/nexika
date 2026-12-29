#!/usr/bin/env python3
"""How many paired task-runs an A/B run of the agent benchmark needs (#395, #450).

Each task is run in both arms, so each task-run is a pair. A pair where both arms solve, or both
fail, says nothing about the difference; only the discordant pairs (one arm solved, the other
didn't) do. McNemar's test works on those, and its sample size (Connor, 1987) is

    n = (z(1 - alpha/2) * sqrt(psi) + z(power) * sqrt(psi - delta**2))**2 / delta**2

where psi is the share of discordant pairs and delta the gain to detect, both as fractions.

A second run of the same task is worth less than a new task when runs of one task agree with
each other. `icc` (the intra-class correlation of the paired difference) measures that: r runs
of one task count as r / (1 + (r - 1) * icc) pairs.

    sizing.py observe A.csv:A B.csv:B [I.csv:I ...] [--skip "<15 min fix"] [--blind]
    sizing.py plan --psi 0.11 --gain 3 --gain 5 --pool 305 --icc 0.2 --cost 0.069 --cost 0.125
"""

import argparse
import csv
import math
import statistics
import sys

ALPHA = 0.05
POWER = 0.80
MAX_RUNS = 20  # no plan repeats a task more often than this
_Z = statistics.NormalDist()


def _z(p):
    return _Z.inv_cdf(p)


def pairs_needed(psi, delta, alpha=ALPHA, power=POWER):
    """Pairs a two-sided McNemar test needs to detect `delta` when `psi` of pairs are discordant."""
    delta = abs(delta)
    if not 0 < delta < psi:
        raise ValueError(f"the gain ({delta}) must be above 0 and below the discordant share ({psi})")
    root = _z(1 - alpha / 2) * math.sqrt(psi) + _z(power) * math.sqrt(psi - delta ** 2)
    return math.ceil(root ** 2 / delta ** 2)


def power(pairs, psi, delta, alpha=ALPHA):
    """Chance that `pairs` pairs show a true gain of `delta` at two-sided level `alpha`."""
    delta = abs(delta)
    edge = _z(1 - alpha / 2) * math.sqrt(psi)
    return _Z.cdf((delta * math.sqrt(pairs) - edge) / math.sqrt(psi - delta ** 2))


def noninferiority_pairs(psi, margin, alpha=ALPHA, power=POWER):
    """Pairs for the 95% interval's lower bound to stay above -margin when there is no true change."""
    return math.ceil((_z(1 - alpha / 2) + _z(power)) ** 2 * psi / margin ** 2)


def effective_pairs(runs_per_task, icc):
    """How many independent pairs these runs are worth."""
    return sum(r / (1 + (r - 1) * icc) for r in runs_per_task)


def smallest_design(needed, pool, icc, max_runs=MAX_RUNS):
    """(tasks, task-runs per arm) reaching `needed` effective pairs from `pool` tasks, or None.

    New tasks come first; past the pool, runs are spread evenly over all tasks."""
    if needed <= pool:
        return needed, needed
    for total in range(pool + 1, pool * max_runs + 1):
        runs, extra = divmod(total, pool)
        spread = [runs + 1] * extra + [runs] * (pool - extra)
        if effective_pairs(spread, icc) >= needed - 1e-9:
            return pool, total
    return None


def load(path, arm, skip=()):
    """{(task, run): row} for one arm of a benchmark results.csv, valid runs only."""
    with open(path, newline="") as fh:
        return {(row["instance_id"], int(row["run"])): row for row in csv.DictReader(fh)
                if row["arm"] == arm and row["valid"] == "True" and row["difficulty"] not in skip}


def discordance(rows_a, rows_b, measure):
    """Pairs on the same task and run number, and how many went only one arm's way."""
    keys = rows_a.keys() & rows_b.keys()

    def hit(rows, key):
        return rows[key][measure] == "True"

    b_only = sum(1 for k in keys if hit(rows_b, k) and not hit(rows_a, k))
    a_only = sum(1 for k in keys if hit(rows_a, k) and not hit(rows_b, k))
    return {"pairs": len(keys), "b_only": b_only, "a_only": a_only}


def mean_cost(rows):
    return statistics.mean(float(row["cost_usd"] or 0) for row in rows.values())


def _side(text):
    path, _, arm = text.rpartition(":")
    return path, arm


def cmd_observe(args):
    """Each other arm against the baseline. --blind prints only how often the arms disagree, never
    which way, so an interim check can re-size a run without seeing who is ahead (#395)."""
    path_a, arm_a = _side(args.a)
    rows_a = load(path_a, arm_a, args.skip)
    pooled = {m: [0, 0] for m in ("resolved", "regression")}
    print(f"{arm_a} ${mean_cost(rows_a):.3f} per run")
    for side in args.b:
        path_b, arm_b = _side(side)
        rows_b = load(path_b, arm_b, args.skip)
        print(f"{arm_b} vs {arm_a}: {arm_b} ${mean_cost(rows_b):.3f} per run")
        for measure in ("resolved", "regression"):
            c = discordance(rows_a, rows_b, measure)
            share = (c["b_only"] + c["a_only"]) / c["pairs"]
            pooled[measure][0] += c["pairs"]
            pooled[measure][1] += c["b_only"] + c["a_only"]
            sides = "" if args.blind else f"{arm_b} only {c['b_only']}, {arm_a} only {c['a_only']}, "
            print(f"  {measure}: {c['pairs']} pairs, {sides}discordant {share:.3f}")
    if len(args.b) > 1:
        for measure, (pairs, discordant) in pooled.items():
            print(f"{measure}, pooled: {pairs} pairs, discordant {discordant / pairs:.3f}")


def _plan_row(label, needed, args):
    design = smallest_design(needed, args.pool, args.icc)
    if design is None:
        return f"| {label} | {needed} | - | - | out of reach: more than {MAX_RUNS} runs per task |"
    tasks, runs = design
    return f"| {label} | {needed} | {tasks} | {runs} | ${runs * sum(args.cost):.0f} |"


def cmd_plan(args):
    print(f"psi {args.psi}, pool {args.pool} tasks, icc {args.icc}, alpha {ALPHA}, power {POWER:.0%}\n")
    print("| Target | Pairs needed | Tasks | Task-runs per arm | Cost, all arms |")
    print("|---|---|---|---|---|")
    for gain in args.gain:
        print(_plan_row(f"{gain:+g} pts", pairs_needed(args.psi, gain / 100), args))
    if args.margin:
        print(_plan_row(f"not worse than -{args.margin:g} pts",
                        noninferiority_pairs(args.psi, args.margin / 100), args))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    obs = sub.add_parser("observe", help="discordant pairs between two arms of results.csv files")
    obs.add_argument("a", help="PATH:ARM of the baseline")
    obs.add_argument("b", nargs="+", help="PATH:ARM of each other arm")
    obs.add_argument("--blind", action="store_true", help="only the discordant share, not who won")
    obs.add_argument("--skip", action="append", default=[], help="difficulty to leave out")
    obs.set_defaults(func=cmd_observe)
    plan = sub.add_parser("plan", help="tasks, runs and cost for each target")
    plan.add_argument("--psi", type=float, required=True, help="share of discordant pairs")
    plan.add_argument("--gain", type=float, action="append", default=[], help="points to detect")
    plan.add_argument("--margin", type=float, help="non-inferiority margin in points")
    plan.add_argument("--pool", type=int, required=True, help="tasks available")
    plan.add_argument("--icc", type=float, default=0.0, help="agreement between runs of one task")
    plan.add_argument("--cost", type=float, action="append", default=[], help="$ per run, once per arm")
    plan.set_defaults(func=cmd_plan)
    args = parser.parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    sys.exit(main())
