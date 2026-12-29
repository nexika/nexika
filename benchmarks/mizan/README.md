# mizan benchmark

mizan's first test (#466). Two questions, from the draft pass line in #391:

- **CI:** when a CI run on the session's branch fails, how long until mizan's band shows it?
- **Context:** when a session reaches auto-compact, did the band warn about the context before it, and how early?

Draft pass line: a failed CI run shows within 2 minutes, and a context warning comes before auto-compact in at
least 90% of cases.

```bash
python3 benchmarks/mizan/bench.py                  # the report as Markdown
python3 benchmarks/mizan/bench.py --json           # the same as JSON, with every case
python3 benchmarks/mizan/bench.py --check          # exit 1 if a case got worse than the baseline
python3 benchmarks/mizan/bench.py --save-baseline  # after collecting again, or after a change that does better
```

It runs offline in about a second: nothing is fetched, no command runs and no model is called (0 tokens).

## Results (29 Dec 2026, mizan 0.4.1)

| Draft pass line | Result | |
|---|---|---|
| A failed CI run shows within 2 minutes | 24 of 24 real failed runs; median 50 s, max 71 s after the run ended | met, on replayed sessions (see below) |
| A context warning before auto-compact | 0 of 9 auto-compactions | **not met** |

**Context: mizan never warned.** In all 9 auto-compactions the band read `Context fresh` (21% to 37%) at the last
reply before it. mizan's levels are a share of the context window, which Claude Code reports as 1,000,000 tokens
for these sessions. Claude Code compacted far below that, in two ways:

- **At a size limit (3 of 9):** a reply a few seconds before, at 365,000 to 368,000 tokens (about 37% of the
  window). mizan turns mid at 40% and full at 75%, so it never got there.
- **After a long pause (6 of 9):** about 55 minutes after the last reply, with nobody working, at 211,000 to 256,000
  tokens (21% to 26%).

No session that never compacted went above 30% (22 sessions), so today's thresholds also gave no false alarm.
The report tries other thresholds on the same sessions (tuned on what they are scored on, so only a hint):
`context_mid` 20% and `context_full` 30% warn before all 9, the red "full" before the 3 at the limit, and in 1 of
the 22 sessions that never compacted.

**CI: within 2 minutes, on replayed sessions.** No real session had a CI failure on its branch while it was open
(counts below), so each of this repo's 24 failed runs since 1 Oct is replayed with a session opened on its branch
30 minutes before. When the commit was pushed from that session, mizan showed the failure 17 to 71 seconds after
the run ended (once 64 s before, when a job failed first and the pull request's checks named it), and named every
failed job within 71 seconds. When the run was started elsewhere (a re-run, or a push from another machine) while
the session sat on the commit with nothing changing, 22 of 24 showed within 2 minutes; the slowest took 127 s and
1,718 s. After 10 quiet minutes mizan polls four times less often (every 6 minutes), so a short run can start and
end between two polls. The 1,718 s case is a run GitHub marks failed whose only unsuccessful job was cancelled:
through the pull request's checks mizan shows it as cancelled, and it shows "failed" only after the pull request
closes and mizan reads the run list instead.

## What was replayed, and how

### Context

`cases/context.json` holds one timeline per session: seconds since the session started, the context tokens of each
reply (input plus cache read plus cache written, as the request held them), and each compaction with its trigger
and size. mizan's own level function, `snapshot.context_level`, reads each reply's share of the window with mizan's
default settings (a temporary `MIZAN_HOME`). A warning is the band turning mid (yellow) or full (red, when mizan
saves the handoff and offers `/clear`). "How early" is from the first reply that turned it, since the compaction
before, to the compaction.

The band updates on every context change and every 15 seconds, so the replay takes the level as shown when the reply
arrived. The mod's own flow at full (save the handoff, fill `/clear`) is TypeScript in `hooks/register.tsx` and is
not replayed; it follows the level, which is.

**Selection rule:** every top-level Claude Code transcript on the maintainer's machine (all projects; subagents'
own transcripts left out) of an interactive session (entrypoint `cli`, not `claude -p`) that started 30 Nov to
28 Dec 2026 (UTC) and has at least one reply. Claude Code keeps 30 days of transcripts, so 30 Nov is the oldest
there is. None chosen by hand. Of 68 transcripts, 29 match, 27 with a reply; 5 reached auto-compact, 9 times in
all; none was compacted by hand.

**Window:** transcripts do not record the context window. mizan's own status files recorded 1,000,000 tokens for
every session they still hold (2), and every session here ran the same model, so the cases use that.

### CI

`cases/ci.json` holds each failed run of this repo (event `push` or `pull_request`: a branch a person can have
checked out; merge-queue runs left out) with its branch's runs from 6 hours before to an hour after, every run's
jobs with their times, and the pull request open on the branch. This is public data of this repo.

A session is replayed on the branch, opened 30 minutes before the failed run was created. Every 15 seconds, like
the mod, it reads mizan's cache (`forge.cached`); when that says a refresh is due and none is running, mizan's own
`forge.refresh` runs with gh answered from the stored runs as they stood at that moment. The refresh lands after the
gh calls it made, at 1.08 s each (the median of five `gh run list` calls when collected). The first tick that shows
this run failed, at its commit, is when the person sees it.

What the replay assumes:
- **Pushed here:** the local commit is the newest one CI started for, from the moment its run was created (it was
  pushed from this session). **Started elsewhere:** the failed run's commit was checked out all along.
- A run counts as finished at its `updatedAt` and a job at its `completedAt`; GitHub's own delay in reporting them
  is not in the data.
- tabib's triage is left out: mizan stores the CI result before asking tabib, so it does not delay the band.
- gh never fails or times out.

**Selection rule:** every failed run (`failure`, `timed_out`, `startup_failure`) of nexika/nexika with event `push`
or `pull_request`, created on or after 1 Oct 2026: 24 of 27 failed runs (3 were merge-queue runs).

**Real sessions:** of the 29 sessions above, 3 worked in a checkout of this repo, none recorded its branch (they
were started in the home folder, where Claude Code records `HEAD`), and this repo had no failed run at all from
30 Nov to 28 Dec. So no failure happened on a session's branch while it was open: the CI half of the pass line
cannot be measured on real sessions yet.

## Privacy

The transcripts are private conversations. `collect.py` keeps only derived timelines: seconds since the session
started (no dates), token counts, compaction moments, triggers and sizes, and the window. No message text, prompt,
file content, path, branch, project name or session id is stored: a session is named by the first 12 characters
of a salted SHA-256 of its id. Everything stored goes through `common/secrets.py`'s `redact`, and `collect.py`
refuses to write a file that still holds a home path or a secret. `tests/test_mizan_bench.py` checks that the
stored sessions hold only these fields, and that a transcript with text, a path and a session id gives back only
numbers and the hash.

## Collecting again

```bash
python3 benchmarks/mizan/collect.py context --since 2026-11-30 --until 2026-12-28
python3 benchmarks/mizan/collect.py ci --repo nexika/nexika --since 2026-10-01 --sessions-since 2026-11-30 --until 2026-12-28
python3 benchmarks/mizan/bench.py --save-baseline
```

`context` reads `~/.claude/projects` (`CLAUDE_PROJECTS` moves it) and mizan's status files for the window
(`--window` sets it). `ci` reads gh and the transcripts' working folders, to count the real sessions.

## Limits

- **The CI result is on replayed sessions, not on real ones**, because no real session had a failure on its
  branch. It measures mizan's polling and parsing on real run timelines, not whether the person looked.
- 24 runs from one repo whose CI takes 2 to 20 minutes. A slower or faster CI changes what "started elsewhere"
  costs, since it decides whether a run starts and ends between two slow polls.
- 9 compactions from 5 sessions of one person, on one model and one window. Claude Code decides when to compact,
  and that may change with its version.
- The status line fallback is not replayed: it updates only when Claude Code redraws it, not every 15 seconds.
