# Sizing the next paid A/B run (#395, #450)

Three pilots put Nexika ahead of Claude Code alone by 3 to 5 points of solve rate, never beyond
noise (#333). #395 asks how big the next run must be to see the gain worth having. #450 asks
whether itqan lowers regressions. This page answers both from the pilots' own data. **No paid run
was made for it.** The numbers come from `sizing.py` (below) and the results already in
`~/nexika-bench/`.

## Short answer

- **+5 points: affordable.** About 360 task-runs per arm on the 305 medium and hard tasks of
  SWE-bench Verified: **$70** for Claude Code alone against Nexika.
- **+3 points: too costly to detect.** About 2,060 task-runs per arm (every task 7 times): **$400**.
- **#450's regression question: too costly to detect a realistic change.** Regressions happen in 2 to
  6 runs in 100. Seeing a drop of 2 per 100 needs about 860 task-runs per arm in two arms ($138 on
  its own). A drop of 1 per 100 is out of reach on SWE-bench Verified. The run can only put an
  interval on it.
- **#450's solve line** (itqan's solve rate not worse than −5 points) needs about the same size as
  +5, so a third arm costs **$35 more**.

## Options

Arms: **A** = Claude Code alone. **N** = Nexika as on `main` after #393 (all 12 plugins, today's
arm B). **I** = itqan only, the one ablation, for #450. All runs on Sonnet, one task-run = one
paired comparison.

| Option | What it can show (80% power, α = 0.05) | Arms | Tasks | Task-runs per arm | Runs in all | Cost |
|---|---|---|---|---|---|---|
| 1 | N vs A: a gain of **+8** pts | A, N | 133 | 133 | 266 | $26 |
| 2 | N vs A: a gain of **+5** pts | A, N | 305 | 362 | 724 | $70 |
| 3 | Option 2, and I vs A: solve rate **not worse than −5** pts; regressions down by 3 per 100 | A, N, I | 305 | 367 | 1,101 | $105 |
| 4 | Option 2, and I vs A: regressions down by **2** per 100 | A, N, I | 305 | A, I: 856; N: 362 | 2,074 | $183 |
| 5 | N vs A: a gain of **+3** pts | A, N | 305 | 2,061 | 4,122 | $400 |

How likely each size is to see a gain if it is really there:

| True gain of N over A | 133 pairs (option 1) | 343 pairs (options 2–4) | 957 pairs (option 5) |
|---|---|---|---|
| +3 pts (about pilot 2's) | 18% | 39% | 80% |
| +5 pts (about pilot 3's) | 41% | 80% | 100% |
| +8 pts | 80% | 100% | 100% |

So option 2 has roughly a 2-in-5 chance of seeing a true +3 gain. If the gain is +3 or less, only
option 5 sees it, and at $400 that's past any budget discussed so far.

**Recommendation: option 3 ($105), or option 2 ($70) if #395 must fit in Group 3's $100.** Option 3 is the
smallest run that answers #395 at +5 points and #450's draft pass line in one go. A is shared by both
comparisons. Option 4 costs $78 more and still couldn't detect a 1-per-100 change, so it isn't worth
it. Option 1 is cheap but the pilots already make +8 unlikely (pilot 2's interval ends at +9).

Option 3 exceeds the $100 approved for all of Group 3 (#395's run, itqan, barq, hafiz and bayan).
The maintainer must choose between: option 3 with a bigger budget, or option 2 inside the $100.

## Where the numbers come from

### Only discordant pairs count, and they are mostly noise

McNemar's test compares two arms on the same tasks. A task both arms solve, or both fail, tells
nothing about the difference. Only the **discordant** pairs do: one arm solved and the other didn't.
The size a run needs depends on how many pairs are discordant (ψ) and on the gain to detect (δ).

Medium and hard tasks only (why: next section), from `sizing.py observe`:

| Comparison | Run | Pairs | Only the second arm solved | Only the first solved | ψ, solved | ψ, regressions |
|---|---|---|---|---|---|---|
| A vs B | pilot 2 | 85 | 6 | 3 | 0.106 | 0.024 |
| A vs itqan | pilot 2 | 85 | 6 | 5 | 0.129 | 0.047 |
| A vs itqan with the #344 note | pilot 2 / #344 | 85 | 8 | 5 | 0.153 | 0.035 |
| A vs siyaq | pilot 2 | 85 | 5 | 4 | 0.106 | 0.024 |
| A vs haris+barq | pilot 2 | 85 | 6 | 4 | 0.118 | 0.000 |
| B vs B (#393's small change) | guard-393 | 84 | 5 | 3 | 0.095 | 0.048 |
| haris+barq vs itself, 18 days later | pilot 2 / guard-386 | 85 | 5 | 4 | 0.106 | 0.024 |
| B vs B (#336/#345) | guard-336-345 | 83 | 11 | 4 | 0.181 | 0.024 |
| A vs B, hard tasks, 3 runs | pilot 3 | 126 | 14 | 8 | 0.175 | 0.048 |

Two arms that are almost the same (B against B, haris+barq against itself) disagree as often as A
against B. In pilot 3, two runs of the **same** arm on the same hard task disagreed in 14% (A) and
16% (B) of cases. So most discordant pairs come from Sonnet's run-to-run variation, not from Nexika.
This is why the pilots can't settle a 3-to-5-point question: each task-run is a coin toss on
about 1 task in 10.

**Used here:** ψ = 0.11 for solved (medium tasks 0.10, hard tasks 0.14 in pilot 2 and 0.175 in pilot 3, weighted by the pool),
and ψ = 0.04 for regressions.

### Leave out the easy tasks

On the 15 tasks "<15 min fix" in pilot 2, 7 comparisons (104 pairs) had **zero** discordant pairs:
every arm solves them every time. They cost money and say nothing. The run uses the 261 medium
("15 min – 1 hour") and 45 hard ("1–4 hours", ">4 hours") tasks of SWE-bench Verified, minus
`django__django-10554`, which every arm's fix crashes. That leaves **305 tasks**.

A gain measured on these 305 tasks is a gain on the full 500 scaled by 305/500: **+5 points on the
305 is about +3 points on all of SWE-bench Verified**, as long as easy tasks stay at 100%. In pilot
2's terms (+3 points on its 100 tasks), option 2 is the right size.

Verified has only 45 hard tasks, and pilot 3 already used them all. A hard-only run can only grow by
repeating them, which brings in the next point.

### A repeated run is worth less than a new task

When the pool runs out, the plan repeats tasks. Runs of one task agree with each other more than
runs of different tasks: in pilot 3, the intra-class correlation of the A−B difference was 0.27
(A vs B), 0.18 (A vs lean) and 0.15 (lean vs B). **Used here: 0.2.** Then r runs of one task count
as r / (1 + 0.2 (r − 1)) pairs: a second run adds about 0.67 of a new task, and no amount of
repeats is worth more than 5 new tasks. That's why +3 points needs 2,061 task-runs, not 957.
Regressions agree much less between runs (0.02 to 0.06), so 0.05 is used for them.

### The formula

For McNemar's test with α = 0.05 (two-sided) and 80% power (Connor, 1987):

    pairs = (1.96 × √ψ + 0.84 × √(ψ − δ²))² / δ²

The report itself uses a bootstrap interval over tasks and a sign test (`bench.py summary`). At these
sizes they need about as many pairs as McNemar's test, so this formula sizes them too.

For "not worse than −m" (#450's solve line, assuming no true change): pairs = (1.96 + 0.84)² × ψ / m².

### Cost per run

Mean cost per run on medium and hard tasks in the most recent run of each arm:

| Arm | Cost per run | From |
|---|---|---|
| A, Claude Code alone | $0.069 | pilot 2 |
| N, Nexika after #393 | $0.125 | guard-393, the `b-393` arm |
| I, itqan with the #344 note | $0.092 | the #344 run |

The issue quoted $0.10–0.23 per run. Those are pilot 3's costs **per solved task**. Per run, pilot 3
cost $0.07 (A) and $0.14 (B), on hard tasks only. The table uses the per-run costs.

### How sure these sizes are

The sizes move with ψ and the correlation, and both are estimated from 85 to 126 pairs:

| If instead | +3 pts | +5 pts | +8 pts | Regressions −2 |
|---|---|---|---|---|
| ψ = 0.09 (solved) / 0.03 (regressions) | 1,294 runs, $251 | 281 runs, $55 | 108 runs, $21 | 618 runs, $99 |
| **ψ = 0.11 / 0.04 (used)** | **2,061 runs, $400** | **362 runs, $70** | **133 runs, $26** | **856 runs, $138** |
| ψ = 0.15 / 0.05 | out of reach | 551 runs, $107 | 182 runs, $35 | 1,111 runs, $179 |
| correlation 0 instead of 0.2 | 957 runs, $186 | 343 runs, $67 | | |
| correlation 0.3 instead of 0.2 | out of reach | 376 runs, $73 | | |

"Runs" is task-runs per arm; cost covers the two arms compared ($0.069 + $0.125 for solved,
$0.069 + $0.092 for regressions). "Out of reach" means more than 20 runs per task.

Prices and Sonnet have moved since the pilots (Claude Code 2.1.296 and 2.1.312, the sessions
report `claude-sonnet-5-5`). The check below covers both.

## How to run it, once approved

1. A task list of the 305 medium and hard tasks (`bench.py select` with quotas, or a new
   `pilot-4.json`), plus a random second run for the extra tasks (57 for option 2, 62 for option 3).
2. **Check after the first 100 tasks**, without looking at who won: count the discordant pairs (in
   either direction) and the cost per run. If ψ or the cost is clearly higher than above, re-run
   `sizing.py plan` with the new numbers and stop if the run would exceed the budget. Counting
   discordant pairs without their direction doesn't spend any of the test's α.
3. Every paid run goes through `flock ~/nexika-bench/.paid.lock` and `--budget` per run, as before.
4. Report solve rate, regressions, tests run, time, tokens and cost per solved task, each with
   `bench.py summary`'s paired bootstrap interval over tasks (it groups repeated runs by task, so
   the repeats are handled).

N vs A answers #395 and I vs A answers #450. They are two separate questions on separate issues,
so neither result is corrected for the other.

## Limits

- **The gain worth having is a choice, not a measurement.** +5 points on medium and hard tasks is
  the smallest gain an affordable run can see. Whether +5 is worth Nexika's doubled cost per run
  (+$0.056) is the maintainer's call.
- The sizes assume the next run's tasks and noise look like the pilots'. The check in step 2 is
  there because they may not.
- Like every run here, this measures autonomous bug fixing only, with nobody watching
  ([README](README.md), "Not covered here").

## Reproduce

```bash
# Discordant pairs and cost per run between two arms, easy tasks left out (no model calls)
python3 benchmarks/agent/sizing.py observe ~/nexika-bench/pilot-2/results.csv:A \
  ~/nexika-bench/guard-393/b-393/results.csv:B --skip "<15 min fix"

# The table rows
python3 benchmarks/agent/sizing.py plan --psi 0.11 --gain 3 --gain 5 --gain 8 --pool 305 --icc 0.2 \
  --cost 0.069 --cost 0.125
python3 benchmarks/agent/sizing.py plan --psi 0.11 --margin 5 --pool 305 --icc 0.2 --cost 0.069 --cost 0.092
python3 benchmarks/agent/sizing.py plan --psi 0.04 --gain -1 --gain -2 --gain -3 --pool 305 --icc 0.05 \
  --cost 0.069 --cost 0.092
```

`tests/test_agent_sizing.py` checks the formula, the power, the repeated-run rule and the counting.
