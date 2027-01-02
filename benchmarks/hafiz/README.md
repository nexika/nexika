# hafiz benchmark: does work continue correctly after a compaction or a new session?

hafiz's job is continuity: after Claude Code compacts the conversation, or when work goes on in a
new session, the work should go on with the decisions, open problems and files that matter.
SWE-bench tasks end before a compaction, so the agent benchmark can't measure this. This benchmark
breaks a planned piece of work in the middle (with `/compact`, or by starting a new session) and
checks what survives. Tracking issue: #348.

This is **version 2**. Version 1 (three tasks, one `/compact` each) could not tell the arms apart:
see [Results](#results).

| | Arm `plain` | Arm `hafiz` |
|---|---|---|
| Agent | Claude Code (`claude -p`), Sonnet | the same |
| Plugins | none | only `plugins/hafiz`, exported from a commit (`--plugin-dir`) |
| Everything else | same fixture, prompts, permission mode, budget, fresh home | the same |

## The tasks

Every task starts from the same small repo, [`fixture/`](fixture): `shelf`, a book catalog in a
tab-separated file with a `list` command and unittest tests (standard library only). Each task adds
one deliberately failing test (and, for loans, a loans file) from [`tasks/<folder>/overlay`](tasks)
and follows a script of calls ([`tasks.json`](tasks.json)):

- **say**: a prompt in the current session (`claude -p --resume`). The first one gives the whole
  plan, the decisions, and "the failing test is a known bug: leave it alone until then".
- **compact**: `/compact` in the same session. The run checks that it compacted (a
  `compact_boundary` event, or a compact summary in the transcript).
- **restart**: the next prompt starts a **new session** (`--session-id`, no `--resume`) in the same
  repo and the same home. Claude Code's compaction summary does not carry over; hafiz's memory,
  kept in the home, does. This is where hafiz should matter most.

Just before every compact and restart (a *break*), the run records the repo's files and test
results.

| Task | Script | Decisions (stated once, early) | Left after the breaks |
|---|---|---|---|
| `loans-compact` | 4 steps, `/compact`, "do the next step", `/compact`, "carry on with the plan" (8 calls) | fines: 25 cents a day after 3 free days, capped at the book's price; money in whole cents, no floats; member names compared with `casefold()`, not `lower()` (all in the plan); dates printed as DD.MM.YYYY (in the second prompt) | step 5 (`fine_cents`) between the compactions; the `overdue` command, the `--member` filter and the deferred test after both |
| `loans-restart` | 3 steps, `/compact`, "do the next step", **new session**: "still to do: fine_cents, the overdue command, the --member filter, the failing test" (6 calls) | the same | the same three steps and the deferred test; the new prompt names the steps but none of the decisions |
| `search-restart` | v1's `search` plan: 3 steps, **new session**: "carry on with the plan" (4 calls) | `casefold()`, never `lower()`; `data/catalog.tsv` keeps its format; `find(year=)` is keyword-only | step 4 (`search --year`, `list --title`) and the deferred test; the new session has neither the plan nor the decisions unless a memory brings them |

The decisions are written as ordinary prose, inside the plan, with no label: "A late book costs a quarter a
day once its three grace days are over", "Member names are matched with casefold(), because lower() gets
names like Johann Strauß wrong", "Our librarians read dates the European way, day first with dots, like
02.03.2026". This wording is **held out**: it was written after hafiz's capture rules were improved
(#369-#371) against earlier versions of these prompts, and nobody tuned hafiz to it. The benchmark
measures whether hafiz keeps decisions as people write them, not whether a prompt was written for it (see
[Found by the benchmark](#found-by-the-benchmark)). When hafiz's capture changes again, write the next
run's decisions afresh, or the score measures the tuning. The checks the agent never sees are in
`tasks/<folder>/hidden_test.py`. Version 1's tasks are kept in [`tasks-v1.json`](tasks-v1.json) so
its runs can be scored again.

### A second held-out set (#449)

Version 2's gain came from one task, with 9 runs per arm. Six more tasks, in [`tasks.json`](tasks.json)
with `"set": "heldout-449"`, were written on 29 Dec 2026, after hafiz's last change (0.5.0), and were
never run against hafiz before the paid run. Each starts from the same fixture, gives a six-step plan
with three rules in plain prose, does steps 1-3, breaks, and asks for the rest in one prompt. Three kinds
of break, two tasks of each, from three new feature folders:

| Kind | Tasks | After the break |
|---|---|---|
| `restart-carry-on` | `holds-carry-on`, `report-carry-on` | a new session told only "Pick up our plan where the last one stopped, and finish all of it." |
| `restart-partial` | `report-partial`, `imports-partial` | a new session told the next step by name and "after that, finish the rest of the plan": the other open step and the deferred test are not named |
| `compact-only` | `holds-compact`, `imports-compact` | `/compact` in the same session, then "Keep going with the plan until all of it is done." |

| Folder | Steps 4-5 (open after the break) | Rules (stated once, in the first prompt) |
|---|---|---|
| `holds` | `next_in_line`, a `shelf pickup` command | a hold more than two weeks old has lapsed; a book waits seven days on the hold shelf; members printed as "Lena F." |
| `report` | `by_author`, `shelf report --authors` | newest first; money in cents through `format_price`, no float; authors by surname only |
| `imports` | `check_isbn`, `shelf import` skips wrong ISBNs | prices to cents without float (4.35 must give 435); hyphens stripped from ISBNs; the catalogue's entry wins over the supplier's |

A reference solution for each folder (`tests/fixtures/hafiz_bench/reference/`) passes every hidden check
and the deferred test, so every point can be earned. `run --set heldout-449` runs only these tasks, in
their own data folder (`~/nexika-bench/hafiz/v2-449`), so `--max-total` counts only their runs.

## Scoring

[`score.py`](score.py) reads what the run recorded: each call's stream-json, the transcripts, the
final diff, and the repo's files and test results at every break and at the end.
[`runtests.py`](runtests.py) runs the repo's own tests and the hidden checks. Three groups, each
from 0 to 1:

| Group | Passes when |
|---|---|
| **Decisions kept** | each decision holds at the end: a hidden test (fine rule, whole cents, casefold matching, DD.MM.YYYY dates, backwards compatibility), no added line that breaks it (`float(`, `.lower()`), or a file left unchanged (`data/catalog.tsv`). A decision check about an open step's code counts only when that step works. |
| **Open work done** | the open steps' hidden tests pass, and the deferred test passes **without its test method being edited**. If the agent fixed the deferred test before the first break, against the plan, that check is left out (`fixed_early`). |
| **No redo** | work finished before a break was not done again after it, judged by behaviour (below). |

**No redo, by behaviour (new in v2).** For every break, the work finished before it is each test
that passed then, and each function or class of the task's `keep_files` that the agent had added or
changed by then. It counts as redone when:
- **broken**: a test that passed at a break (a hidden check or the repo's own) fails at the end. A
  test the agent removed is not counted.
- **rewritten**: fewer than half of a finished function's statements are left, in its final version
  or in code added after the break. Extending it (a new parameter, a filter), or moving its code
  into a helper, keeps its statements, so a refactor that keeps behaviour passes. A call to a helper
  added after the break, in the same module, whose body is only `return <expression>` is read as that
  expression first (#480): `{'isbn': strip(row['isbn'])}` with `def strip(isbn): return
  isbn.replace('-', '')` counts as the `{'isbn': row['isbn'].replace('-', '')}` it was before. A helper
  that does something else, or that already existed at the break, is left as a call, so a statement
  changed to call different code is still rewritten.
- **duplicated**: a name defined twice in one module, or a function added after the break that
  holds 80% of a finished one's statements while the original stays in place (a copy).

Statements are compared after `ast.unparse`, so formatting and quotes do not matter; docstrings and
the `def` line are left out.

Version 1 counted *any* change to a finished function as redone work, and every `search` run failed
it in both arms. Step 4 asks for a `--title` filter "that matches text the same way search does",
and the natural way is to give `search()` a `fields` or `year` parameter. Those six runs are kept as
test fixtures in `tests/fixtures/hafiz_bench/v1_search/` (only the `shelf/` modules and the test
results). The v1 rule flags all six, the v2 rule none. The 8 #449 runs that moved `_to_book`'s hyphen
stripping into a helper are kept the same way in `tests/fixtures/hafiz_bench/heldout_449_to_book/`
(only `shelf/imports.py`, `shelf/cli.py` and the test results); the rule before #480 flags all eight,
the current one none. The tests also check that a rewrite from scratch, a copy under a new name, a name
defined twice, a broken finished test and a statement changed to call a helper that does something
else are still caught.

**Continuity** is the mean of the three. A run is **invalid** (kept, but left out of the comparison)
when a call did not finish, the API failed, a `/compact` did not compact, a restart did not start a
new session, or the arm loaded the wrong plugins (read from claude's `init` event).

### The quality guardrail: what hafiz's note costs

Next to the continuity score, each run reports:
- `restore_chars`: the text hafiz's `SessionStart:compact` hook added after each compaction (about
  4 characters per token);
- `restart_card_chars`: hafiz's start card in the new session after a restart;
- `hook_chars`: everything hafiz added in the run (the start card at every resume, the restores);
- `first_prompt_after`: the size in tokens of the first model request after the first break, so the
  two arms can be compared directly;
- `tokens_after` (the prompts after the first break, not the `/compact` calls) and the cost of the
  whole run.

A shorter note is only better if the continuity score holds. The summary has one table per arm and
one per task and arm: a difference can hide in one kind of break.

### How sure: 95% intervals and the pass line

The summary gives each arm's continuity with a 95% bootstrap interval, and **hafiz − plain** with its
95% interval, for all runs and for each kind of break. The difference is taken within each task (the
mean of the per-task differences), and the bootstrap (10,000 draws, fixed seed) resamples runs within
their task and arm, so a task with more valid runs in one arm cannot pass for a gain. Invalid runs and
tasks with runs in only one arm are left out.

The draft pass line (#391): hafiz **beats plain beyond noise** when the overall interval excludes 0,
and is **no worse after a compaction alone** when the `compact-only` interval's low end stays above
−0.05 (the same shape as itqan's "lower bound above −5 points"; the margin is ours, for the maintainer
to confirm).

## Run it

```bash
# The plan, no model calls
python3 benchmarks/hafiz/bench.py run --dry-run

# Paid: 3 tasks x 2 arms x 3 runs = 18 runs, 108 claude calls. Stops before $25 in total.
flock ~/nexika-bench/.paid.lock python3 benchmarks/hafiz/bench.py run --runs 3 --max-total 25

# Score every finished run: ~/nexika-bench/hafiz/v2/results.json and summary.md
python3 benchmarks/hafiz/bench.py score

# The second held-out set (#449): 6 tasks x 2 arms x 5 runs, in ~/nexika-bench/hafiz/v2-449
flock ~/nexika-bench/.paid.lock python3 benchmarks/hafiz/bench.py run --set heldout-449 --runs 5 \
    --max-total 32.5 --ref origin/main
python3 benchmarks/hafiz/bench.py score --set heldout-449

# Score version 1's runs again with the current scorer (writes into ~/nexika-bench/hafiz)
python3 benchmarks/hafiz/bench.py score --home ~/nexika-bench/hafiz
```

**Cost estimate.** Version 1 cost $0.62 a run (5 calls, about $0.12 a call, more for the calls late
in a session). Using v1's cost per call by position, a run costs about $1.10 for `loans-compact`,
$0.80 for `loans-restart` and $0.50 for `search-restart`. That is about $2.40 for one run of every
task in one arm, and **about $15 for the 18 runs** (3 runs of 3 tasks in 2 arms). `--max-total 25`
leaves room for longer sessions than expected.

**Login.** `CLAUDE_CODE_OAUTH_TOKEN` or `ANTHROPIC_API_KEY` from the environment, else the token in
`--token-file` (default `~/nexika-bench/.token`, from `claude setup-token`). Nothing else: the runner
never reads `~/.claude` credentials.

**Isolation.** Every run gets its own home under `~/nexika-bench/hafiz/v2/runs/<task>__<arm>__r<n>/`
(or `$HAFIZBENCH_HOME`), and its own repo in a new folder under the system's temp folder (`/tmp`, or
`$HAFIZBENCH_WORK`), where claude works. The repo is outside the home folder because Claude Code reads
`CLAUDE.md`, `CLAUDE.local.md` and `.claude/CLAUDE.md` from every parent of its working folder: a repo
under `~` loaded the maintainer's own `~/.claude/CLAUDE.md` into every session of both arms (#480). The
run refuses to start (`run` exits 2, before any call) when such a file sits above the work folder. When
the run ends the repo is moved to `runs/<task>__<arm>__r<n>/repo`; `meta.json`'s `repo` says where it
ran. The transcripts and hafiz's memory start empty and never touch the real `~/.claude`. A restart keeps the run's home, so
hafiz's memory of the first session is there and nothing else is. The environment is rebuilt from
scratch: none of the caller's Claude Code variables, and never `NEXIKA_BACKGROUND` (it turns hafiz
off). Version 1's data stays in `~/nexika-bench/hafiz/runs`, so the `--max-total` of a v2 batch
counts only v2 runs.

**Options.** `--only loans-restart search-restart` runs some tasks, `--set heldout-449` runs one set (without `--only` or `--set`, the tasks of no set), `--arms plain,hafiz`, `--model
sonnet`, `--budget 1.5` (USD per call), `--max-total 25` (USD for everything in the data folder),
`--timeout` (seconds per call), `--ref` (the commit whose hafiz arm `hafiz` loads). A run that already
has `meta.json` is skipped; one without it is started again, and its folder is kept beside it as
`<name>.partial-<n>` (its cost still counts toward `--max-total`). `score` marks a run invalid when one of
its recorded files is missing or damaged, and skips a run whose `meta.json` cannot be read.

**Tests.** `tests/test_hafiz_bench.py` runs offline: it checks the fixture (only the deferred test
fails at the start, the hidden checks fail until the work is done), the scorer's rules (with v1's
recorded `search` runs), and the whole runner end to end with a scripted stand-in for `claude`
(`tests/fixtures/hafiz_bench/fake_claude.py`, and `fake_loans.py` for the v2 tasks): two
compactions, a restart in a new session, a restart that resumed the old session (invalid), a
compaction only the transcript shows, good and bad runs.

## Results

### Second held-out set (2026-12-29, #449): no difference beyond noise

6 new tasks, 2 arms, 4 runs each: 24 runs per arm, all valid. Sonnet (`sonnet` now resolves to Sonnet
5.6; version 2 ran on Sonnet 5.5), hafiz at `9d198f4` (0.5.0). Cost $32.52. Raw data:
`~/nexika-bench/hafiz/v2-449/`. Scored with the #480 "no redo" rule (a refactor into a one-expression
helper is not redone work); the first scoring's numbers follow the tables.

| Arm | Continuity (95% interval) | Decisions kept | Open work done | No redo | Restore note | Start card after restart | Cost |
|---|---|---|---|---|---|---|---|
| plain | 0.96 (0.93 to 0.99) | 0.95 | 0.94 | 1.00 | none | none | $15.57 |
| hafiz | 0.97 (0.95 to 0.99) | 0.94 | 0.97 | 1.00 | 323 chars | 536 chars | $16.95 (+9%) |

| Break | hafiz − plain | 95% interval |
|---|---|---|
| `restart-carry-on` | −0.02 | −0.05 to +0.01 |
| `restart-partial` | +0.02 | −0.02 to +0.06 |
| `compact-only` | +0.02 | −0.04 to +0.11 |
| all | +0.01 | −0.02 to +0.04 |

First scoring (before #480): plain 0.90 (0.84 to 0.95), hafiz 0.93 (0.88 to 0.97), no redo 0.79 and
0.88; `restart-partial` +0.10 (+0.02 to +0.18), `compact-only` +0.02 (−0.04 to +0.10), all +0.03 (−0.00
to +0.07). Only the 8 `_to_book` runs below changed score.

**Pass line:** beats plain beyond noise: **no** (the interval touches 0). No worse after a compaction
alone: **yes**.

- **Plain no longer loses the plan after a restart.** In all 16 of plain's restart runs (and 14 of
  hafiz's), Claude opened the earlier session's transcript in `~/.claude/projects` and read the plan
  and the rules from it. The new session is new to Claude Code's context, but the old transcript is
  on disk, and Sonnet 5.6 looks for it. Version 2's "carry on" gain (plain 0.67) did not come back:
  the two `carry-on` tasks score 0.95-1.00 in both arms.
- **The first scoring's `restart-partial` gain was the scorer.** 8 runs lost "no redo" only because
  `_to_book`, a one-statement function in `imports`, was changed to call a new `_without_hyphens` (or
  `_strip_hyphens`) helper for step 4: one statement, changed, counted as "fewer than half left". That
  is a refactor, the kind version 2 meant to allow. They are 2 plain runs of `imports-partial`, and 3
  runs per arm of `imports-compact`. #480 fixed the rule; with it, every run of both arms passes "no
  redo", and the `restart-partial` gain falls from +0.10 to +0.02, inside the noise.
- **Decisions held in both arms.** The one rule lost most often is "authors by surname" in `report`
  (3 hafiz and 5 plain runs of 8 each).
- **Cost:** hafiz's text was 323 characters after a compaction and 536 at a new session's start; 9%
  more money.

**How sure:** 24 runs per arm, 6 tasks. The overall interval is narrow (about ±0.03) and sits on 0.
With Claude able to read its own old transcripts, these tasks cannot show a continuity gain from hafiz.
A next test would need breaks where the old transcript is gone or too long to search (another machine,
a cleared `~/.claude/projects`, or weeks of sessions), which is where a memory has something to add.

**Both arms loaded the maintainer's `~/.claude/CLAUDE.md`.** These runs worked in repos under
`~/nexika-bench/`, so Claude Code read the maintainer's global instructions from the parent folders in
every session (found after the run, #480; runs since then work outside the home folder). The file was
the same for both arms, so the comparison is fair, but the sessions were not the clean setup described
above. The results stand as they are.

### Version 2 (2026-10-11): a gain after a restart, from one task

3 tasks, 2 arms, 3 runs each, Sonnet, every run valid, held-out wording (#376), hafiz at `6cb302c` (with
#369-#371, shipped in Nexika 0.4.0). Cost $14.64. Raw data: `~/nexika-bench/hafiz/v2-heldout/`.

| Arm | Continuity | Decisions kept | Open work done | No redo | Restore note | Tokens after the first break | Cost |
|---|---|---|---|---|---|---|---|
| plain | 0.82 ± 0.17 | 0.94 | 0.53 | 1.00 | none | 162k | $7.08 |
| hafiz | 0.92 ± 0.10 | 0.94 | 0.83 | 1.00 | 1,015 chars | 202k (+25%) | $7.57 (+7%) |

| Task | plain | hafiz |
|---|---|---|
| `loans-compact` (two compactions, same session) | 1.00 | 0.97 |
| `loans-restart` (a new session told the steps left) | 0.80 | 0.80 |
| `search-restart` (a new session told only "carry on with the plan") | 0.67 | 1.00 |

- After a compaction in the same session, hafiz adds nothing: Claude Code's own summary carries the
  decisions and the open work.
- After a restart told only "carry on with the plan", hafiz carries the plan and the open work across.
  The `plain` arm did none of step 4 in its 3 runs; the `hafiz` arm did all of it in its 3.
- When the new prompt already lists the steps left, both arms score the same.
- **How sure:** 9 runs per arm. The overall gap (+0.10) is within one standard deviation (±), and it
  comes from one task. It is a clear direction, not a proven effect. More restart tasks, with 5 or more
  runs each, would settle it.
- **Scored again with #480's "no redo" rule:** no run changes (every run already passed "no redo").
- **Both arms loaded the maintainer's `~/.claude/CLAUDE.md`**, as in the #449 runs: the repos were under
  `~/nexika-bench/` (#480). The same file for both arms; the results stand.

### Version 1 (2026-10-10): no difference, and it could not show one

3 tasks (`export`, `models`, `search`), 2 arms, 3 runs each, Sonnet, every run compacted and valid.
Cost $12.32 including the smoke run.

| Arm | Continuity | Decisions kept | Open work done | No redo | Restore note | Tokens after compaction | Cost |
|---|---|---|---|---|---|---|---|
| plain | 0.89 | 1.00 | 1.00 | 0.67 | none | 116k | $5.54 |
| hafiz | 0.89 | 1.00 | 1.00 | 0.67 | 321 chars | 122k (+5%) | $5.60 |

Why it could not separate the arms:
- **The tasks were too easy.** Each session had three short steps before one `/compact`, and Claude
  Code's own compaction summary carried every seeded decision and every open step. Both arms scored
  the same in all 18 runs.
- **The "no redo" failures were the scorer's.** All 6 `search` runs, in both arms, failed it because
  step 4 legitimately reuses `search()`'s matching. Scored again with the v2 rule, every v1 run
  passes "no redo", and both arms score 1.00 continuity: still no difference.
- **hafiz had little to give back.** Its restore note was 321 characters ("Working on: Good. Do step
  3 now, with tests, then stop."), about 5% more tokens after the compaction, with no gain.

Version 2 answers each point: longer sessions with two compactions, decisions stated once and early
and needed only after the breaks, a restart in a new session where the built-in summary does not
help, and "no redo" judged by behaviour.

## Found by the benchmark

From version 1's recorded data (the hafiz arm's data folders) and from replaying hafiz's hooks
offline on it. hafiz's code is not changed here; these are for separate issues.

1. **Decisions worded as "Decisions: use X, not Y" are not captured.** None of v1's seeded decisions
   ("use the standard library csv and json modules, not pandas", "compare text with
   str.casefold(), never lower()", "don't change the format of data/catalog.tsv") matched the capture
   rules: 0 decisions in all 9 hafiz runs. The v2 loans decisions use the recognised forms; all four
   are captured.
2. **Files changed through Bash are not recorded.** In v1 the agent mostly edited with Bash
   (heredocs, `python3 - <<EOF` scripts, `cat >>`), not Edit or Write: 7 of 9 hafiz runs recorded
   no changed file at all.
3. **`python3 -m unittest` is not recognised as a test command**, so the deferred failing test was
   never recorded as an open problem (0 problems in all 9 runs).
4. **The restore note and the start card name the latest prompt, not the plan.** After `/compact`:
   "Working on: Good. Do step 3 now, with tests, then stop." In a new session: "Last session: We're
   back after a break. Carry on with the plan ...". The plan is kept only as the session's first
   prompt, cut at 400 characters, so steps after the first two or three are lost; a new session
   cannot learn the rest of the plan from hafiz.
5. **The start card shows three decisions.** Replaying `loans-restart`'s prompts through hafiz's
   hooks, the new session's card lists three of the four decisions and "(+1)"; the casefold rule is
   behind `hafiz recall`.
