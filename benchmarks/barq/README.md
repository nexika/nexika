# barq: fewer tokens with the same outcome?

Issue #452. barq answers several questions in one call and sends back less text. This test asks
whether that makes a coding session use fewer tokens without making the work worse.

## The run

| | Arm A (barq off) | Arm barq (barq on) |
|---|---|---|
| Agent | Claude Code (`claude -p`), Sonnet | the same |
| Plugins | none | barq only (`--plugin-dir`), from the commit the run starts at |
| Tasks | pilot 2's 100 SWE-bench Verified tasks, in [`pilot-2.json`](../agent/pilot-2.json)'s order | the same |
| Everything else | the agent benchmark's image, prompt, permission mode and time limit; $0.50 cap per run | the same |

One run per task and arm: 200 runs. The tasks are pilot 2's whole list, fixed before this run, so
nothing was chosen by results. A task whose own gold patch doesn't grade as resolved is left out of
both arms, as in pilot 2 (none was). The harness checks that each run loaded exactly its arm's plugins.

[`run.sh`](run.sh) runs it 10 tasks at a time, each batch under the shared paid-run lock. It starts
no batch whose worst case (20 runs × $0.50 cap × 2 tries) could take the total past $55, the
budget the maintainer approved. Pilot 2's A and haris+barq runs cost $0.06 and $0.07 each, so the
whole run should cost about $14.

## Pass lines (declared before the run)

- **Tokens:** the barq arm uses at least 10% fewer tokens per task: 1 − mean(barq) / mean(A) ≥ 10%.
  Tokens are input, output, cache read and cache write, as in the agent benchmark.
- **Guardrail:** the 95% interval of the solve-rate difference (barq − A) is not all below 0, and
  the interval of the regression difference is not all above 0.

Intervals are 95% bootstrap intervals over tasks, as in the agent benchmark.

```bash
sh benchmarks/barq/run.sh                                    # paid, about $14
python3 benchmarks/barq/compare.py --home ~/nexika-bench/barq-452   # the comparison, free
python3 benchmarks/barq/latency.py                           # hook times, free
```

## What pilot 2 already showed (free)

In pilot 2 (Oct 2026), barq was loaded in two arms, haris+barq and B, 200 runs in all. **The agent
ran barq in none of them.** It used Bash (about 5 calls a task) and rarely Read. So in pilot 2 barq
could only add its session note (about 0.7k tokens on the first request) and save nothing. Against A,
the haris+barq arm used 15% more tokens per task (95% interval −33% to +1% saving); haris's own note
is in that arm too.

## Hook latency

`latency.py` starts each hook as Claude Code does (`python3 <script>`, the event's JSON on stdin),
from this checkout, with this repo as the project and an empty home: 20 runs per hook, the first
reported apart because it builds siyaq's index. Measured 29 Dec 2026 on one Linux machine, Python
3.15, at `9d198f4`.

| Hook | When it runs | First run (ms) | Median (ms) | 90th percentile (ms) |
|---|---|---|---|---|
| barq SessionStart | once per session | 30 | 30 | 31 |
| barq SubagentStart | once per subagent | 18 | 19 | 20 |
| siyaq SessionStart | once per session | 201 | 49 | 51 |
| siyaq UserPromptSubmit (prompt matching off, the default) | every prompt | 40 | 41 | 42 |
| siyaq PreToolUse on Read | every Read, Edit and Write | 56 | 55 | 57 |

Starting Python alone takes about 10 ms here; the rest is each hook's own work. siyaq's first
session in a project builds its index (200 ms); later sessions reuse it.

## Results

Waiting for the paid run; posted in the PR for #452 first.

## Limits

- One run per task and arm, so a single task's tokens are noisy; the interval is over 100 tasks.
- SWE-bench tasks are one-shot bug fixes in Python repos, run with `claude -p` and no person. barq's
  repeated-read cache and `run:test` matter most in long sessions, which these are not.
- Latency is from one machine; Claude Code adds its own overhead around each hook.
