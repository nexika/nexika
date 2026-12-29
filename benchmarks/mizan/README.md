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

## Results (29 Dec 2026: mizan 0.4.1, and after #471)

| Draft pass line | Result | |
|---|---|---|
| A failed CI run shows within 2 minutes | 24 of 24 real failed runs; median 50 s, max 71 s after the run ended | met, on replayed sessions (see below) |
| A context warning before auto-compact at the size limit | mizan 0.4.1: 0 of 3. After #471: **3 of 3**, 10 to 38 minutes before | met after #471, **as fit, not proof** (see below) |

**Context: mizan 0.4.1 never warned.** In all 9 auto-compactions the band read `Context fresh` (21% to 37%) at the
last reply before it. mizan's levels were a share of the context window, which Claude Code reports as 1,000,000
tokens for these sessions. Claude Code compacted far below that, in two ways:

- **At a size limit (3 of 9):** a reply a few seconds before, at 365,000 to 368,000 tokens (about 37% of the
  window). mizan turned mid at 40% and full at 75%, so it never got there.
- **After a long pause (6 of 9):** about 55 minutes after the last reply, with nobody working, at 211,000 to 256,000
  tokens (21% to 26%).

**After #471** the level is a share of the way to the point where Claude Code auto-compacts (`compaction.py`,
the rule below), with mid at 85% and full at 90% of the way:

| | mizan 0.4.1 | After #471 |
|---|---|---|
| Warned (mid or full) before a compaction at the size limit | 0 of 3 | 3 of 3: 38, 29 and 10 minutes before |
| Full (red, the `/clear` offer) before it | 0 of 3 | 3 of 3: 34, 21 and 7 minutes before |
| After an hour away: warned | 0 of 6 | 0 of 6 (not counted, see below) |
| After an hour away: `/mizan` named idle compaction at the last reply | – | 6 of 6 |
| Sessions that never compacted but warned | 0 of 22 | 0 of 22 (highest: 80% of the way) |

**This is fit, not proof.** The rule and its thresholds were chosen after looking at these 9 compactions. The
point itself comes from Claude Code's documentation, not from this data, and the data agrees with it (365,000 to
368,000 tokens against a documented "about 367K"). But mid at 85% was picked so that the one quiet session that
went to 295,000 tokens (80% of the way) does not warn: with mid at 80%, it would (the report's table of other
thresholds). A fresh check needs sessions recorded after this change, collected with the same rule (`collect.py
context --since <the day it ships>`), and scored without moving the thresholds.

**Idle compaction is reported apart.** Claude Code compacts a conversation of 200,000 tokens or more about an hour
after its last request, before its one-hour prompt cache expires. The person has stepped away, so a warning in the
band would reach nobody, and the compaction costs them nothing they were about to use: the next message sends a
summary instead of the whole conversation. These 6 are counted apart and not as misses. Instead, once the context
passes the idle size, `/mizan` says that stepping away for an hour will compact it.

### Claude Code's rule

Documented (code.claude.com docs, read 29 Dec 2026; Claude Code 2.1.358 here):

- On current models with a native 1M window, the default `auto` auto-compact window "is 400K, so your session
  compacts near 400K tokens", and "On `auto` at 400K, compaction runs at about 367K tokens". After `/autocompact
  1M`, "compaction runs at about 967K tokens". Models without a 1M window compact at their context limit (the
  200K boundary). ([model-config](https://code.claude.com/docs/en/model-config#default-auto-compact-thresholds))
- `CLAUDE_CODE_AUTO_COMPACT_WINDOW` sets the window (100,000 or more) and beats `--autocompact` and the
  `autoCompactWindow` setting; `/autocompact` saves a size per model in `modelSettings`;
  `CLAUDE_AUTOCOMPACT_PCT_OVERRIDE` compacts earlier within the window and, on native 1M models, "makes the default
  window 1M"; `DISABLE_AUTO_COMPACT` or `autoCompactEnabled: false` turn it off.
  ([env-vars](https://code.claude.com/docs/en/env-vars), [settings-reference](https://code.claude.com/docs/en/settings-reference))
- Idle compaction (`idleCompaction`, on by default) needs the one-hour prompt cache TTL, a context of at least
  200,000 tokens (`CLAUDE_CODE_IDLE_COMPACT_MIN_TOKENS`, never below 100,000) and "about an hour" since the last
  request. Claude Code's changelog: "a 200K+ token conversation left idle for about 54 minutes is compacted before
  its one-hour prompt cache expires". ([settings-reference](https://code.claude.com/docs/en/settings-reference#idlecompaction),
  [CHANGELOG](https://github.com/anthropics/claude-code/blob/main/CHANGELOG.md))
- The status line's `used_percentage` is, since v2.1.336, "`total_input_tokens` as a percentage of your
  auto-compact window" in a local session. ([statusline](https://code.claude.com/docs/en/statusline))

Inferred, not documented:

- The point sits 33,000 tokens under the window (400K → about 367K and 1M → about 967K), and mizan assumes the same
  gap for every window (200K → about 167K).
- Every session here ran on `auto` at 400K: their 3 compactions at the limit came at 365,000 to 368,000 tokens, and
  the 6 after a pause at 211,000 to 256,000 tokens 54 to 55 minutes after the last reply, which is what the docs
  describe. Transcripts do not record the auto-compact window.
- The mod gives mizan a share of the whole window (mizan's status files hold 28% for 283,606 tokens of 1M), so mizan
  works the point out itself there; it can't see the model, so a size saved per model counts only when every saved
  size agrees. Docs name cases that compact later than 400K on `auto` (a system prompt over 180K, a session resumed
  past 400K); mizan does not know about them and would warn early.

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
and size. mizan's own context function, `snapshot.context_view`, reads each reply as a share of the way to
auto-compact with mizan's default settings (a temporary `MIZAN_HOME`), no environment and no Claude Code settings:
the defaults these sessions ran with. "mizan 0.4.1" replays the old rule, a share of the window with mid at 40%
and full at 75%. A warning is the band turning mid (yellow) or full (red, when mizan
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
- 9 compactions from 5 sessions of one person, on one model and one window; only 3 at the size limit. Claude Code
  decides when to compact, and that may change with its version (the `auto` window is tuned per model).
- The status line fallback is not replayed: it updates only when Claude Code redraws it, not every 15 seconds.
