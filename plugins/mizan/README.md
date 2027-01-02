# mizan (ميزان) - keeps your session in balance

Part of [Nexika](../../README.md). *Mizan* means scale, or balance.

A long Claude Code session drifts out of balance without telling you: the context fills, the
cost climbs, CI fails on the branch, the machine runs out of memory (a full machine once stopped
a build halfway). mizan keeps all of it in one band above the prompt:

```
⎇ feat/login (Loai) · PRs Loai(7) Jean(3) · CI failed: test (py3.10) · RAM 64% · Disk 81%
Context mid 52% · $1.84 · Agent Explore: find the auth code · Task 3/7: Writing tests · haris standard
```

In Arabic (`"lang": "ar"`, or an Arabic system locale):

```
⎇ feat/login (Loai) · طلبات الدمج Loai(7) Jean(3) · فشل الفحص: test (py3.10) · الذاكرة 64% · القرص 81%
السياق متوسط 52% · $1.84 · الوكيل Explore: find the auth code · المهمة 3/7: Writing tests · حارس standard
```

| Part | What it shows |
|---|---|
| **Branch** | the branch and who started it: the author of its pull request when there is one, else of its first commit of its own, else you |
| **PRs / MRs** | open pull requests (GitHub, `gh`) or merge requests (GitLab, `glab`) per person, and `Reviews for you 2` when some wait for your review |
| **CI** | the branch's checks: passed, failed with the job's name, or running with how long so far and about how long is left (`CI running 3m · ~4m left`, from its recent runs) (checked every 90 s, 45 s while running, four times less often after 10 minutes with nothing new); with tabib, the kind of failure (`tabib: only py3.10`, `tabib: flaky?`) and a **Why?** button |
| **Pages** | with lawha, its latest check of the project's pages at this commit: `lawha ✓ 6 widths`, or `lawha: 3 to fix` with a **Fix** button |
| **RAM, Disk** | in use, yellow from 85 %, red from 95 % with a notice |
| **Context** | how far the conversation is on its way to Claude Code's auto-compact: fresh under 85 %, mid 85-90 %, full above 90 % (`context_mid` and `context_full` move them; see below) |
| **Cost** | this session in dollars; with a daily budget set, today's total across sessions |
| **Agent** | the running agent and its task, `+n more` when several run |
| **Task** | where Claude stands in its task list, like `3/7: Writing tests`; without one, its agents are the list (started since your last message, done when they finish) |
| **haris** | its profile, or `haris watching` in watch mode |

`/mizan` opens the details in a pane; `/mizan proof` opens itqan's proof.

## How far to auto-compact

Claude Code compacts a conversation long before its window is full: on a 1M-token window, by default near
400K, at about 367,000 tokens. So mizan's percentage is a share of the way to that point, not of the window.
It finds the point from, in order: the share Claude Code's status line reports (it counts against the
auto-compact window since Claude Code 2.1.336), `CLAUDE_CODE_AUTO_COMPACT_WINDOW` (also from a settings
file's `env` block), an `autoCompactWindow` in Claude Code's settings (also per model, as `/autocompact` saves
it), and Claude Code's default (400K for a 1M window, else the model's window). It then sits about 33,000 tokens under that window, and earlier with
`CLAUDE_AUTOCOMPACT_PCT_OVERRIDE`. With auto-compact off (`DISABLE_AUTO_COMPACT`, `autoCompactEnabled:
false`) it is a share of the window again. `/mizan` shows the point and where it came from.

Claude Code also compacts a conversation of 200,000 tokens or more (`CLAUDE_CODE_IDLE_COMPACT_MIN_TOKENS`)
about an hour after its last reply, before its prompt cache expires (`idleCompaction`). Nobody is there to
read a warning then, so mizan only says so in `/mizan` once the context has passed that size.

## When the context fills

- **mid:** hafiz refreshes the handoff note every few replies, so nothing is lost if you stop.
- **full:** mizan has hafiz save the handoff, then puts `/clear` in the prompt box and says
  *"Context full: your work is saved. Press Enter to start fresh."* You press Enter; mizan
  never clears or compacts the session itself, and never writes over text you are typing (then
  it asks you to type `/clear`). The new session starts with hafiz's handoff card.

## When the work is done

When every task in Claude's list is done, the band asks **"Done. Show me the proof?"**. Yes opens
itqan's proof in the pane: the tests, lint and build checks itqan ran itself, the review verdict
and the requirement checklist (both marked as reported by Claude), the new tests before and after the
change, `UNREVIEWED` when no review was reported, and what nobody checked. With no proof yet, mizan puts
`/itqan:proof` in the prompt for you to send.

## How it works

```
mod (hooks/register.tsx)                             Python core (bin/mizan, stdlib only)
  every 15 s, after each reply,          stdin  ─►     git: branch, creator, remote
  on context/cost changes:                             cache of gh / glab (refreshed in the
  context, cost, agents, task list  ───────────►        background, never waited for)
                                                       RAM, disk; haris and itqan status files
  draws the band and the pane       ◄───────────       the band lines and pane text (EN / AR)
```

The mod only draws and asks. It runs one program, `python3 <plugin>/bin/mizan`, with one of three
fixed subcommands (`status`, `handoff`, `proof`) and the session's figures as JSON on stdin; it
makes no model calls. The core runs only read commands: `git`, and `gh pr list`, `gh pr checks`,
`gh run list`, `gh run view`, `glab mr list`, `glab ci get`, with arguments as a list (no shell).

**Without the mod** (a host that does not load mods): add the status line, which prints the same
two lines (`/mizan:statusline` shows how):

```json
{ "statusLine": { "type": "command", "command": "python3 /path/to/mizan/bin/mizan statusline" } }
```

With it, the Stop hook refreshes the handoff at mid and, at full, saves it and tells you to type
`/clear`.

## Commands

| Command | What it does |
|---|---|
| `/mizan` | details pane: branch, PRs per person, CI jobs, device, context, cost, agents, tasks, haris |
| `/mizan proof` | the latest itqan proof in the pane |
| `/mizan:report` | the same as text, for any host |
| `/mizan:statusline` | set up the status line fallback |
| `/mizan:doctor` | the Nexika plugins installed together: hooks, latency, conflicts, status files |
| `mizan status [--json]`, `report`, `export --json`, `proof [--json]`, `refresh`, `doctor [--json] [--no-latency]` | the helper itself |

`export --json` prints the whole snapshot (schema `nexika.mizan/1`).

## Settings

`~/.claude/nexika/mizan/config.json` (yours to edit; haris keeps Claude out of it):

```json
{ "lang": "auto", "daily_budget_usd": 0, "network": true, "context_mid": 85, "context_full": 90 }
```

- `lang`: `auto` (Arabic for an Arabic locale), `en` or `ar`. `MIZAN_LANG` overrides it.
- `daily_budget_usd`: off at `0`; set, the cost turns yellow at 80 % and red at 100 % of it.
- `context_mid`, `context_full`: where the context turns mid and full, as a share of the way to auto-compact
  (the handoff and the `/clear` offer follow them). Up to mizan 0.4.1 they were a share of the window (40 and 75).
- `network`: `false` stops the gh and glab reads (`MIZAN_OFFLINE=1` too).

## The Nexika family

- **hafiz** saves the handoff (`hafiz handoff --save`), at mid every few replies and at full.
- **haris** guards mizan's code, its folder and the shared status files from Claude, and shows its
  profile in the band.
- **siyaq** reads mizan's level and loads less project knowledge as the context fills: normal,
  half at mid, only the strongest match as a summary when full.
- **itqan** makes the proof (`/itqan:proof`) that mizan shows.
- **tabib** sorts a failed CI run once per run (no AI) when mizan sees it; Why? puts
  `/tabib:diagnose` in the prompt, and the pane shows the cause it found.
- **lawha** checks the project's pages on every screen; the band shows its latest check of this
  commit, Fix puts `/lawha:check --fix` in the prompt, and the pane lists the problems and the
  report. mizan reads only checks lawha saved in its own (haris-guarded) folder.
- **amin**, **manar**, **barq** and **prof** each say one thing: the band shows how many projects
  amin found ready to release and how many prof reviews are due; the pane adds manar's last
  checklist score and what barq saved today (or cost more, when it did).
- `mizan doctor` (or `/mizan:doctor`) looks at the installed Nexika plugins as a group: their
  hooks and how long each takes (run once with a dummy event in a throwaway home), known
  conflicts (bayan with Claude Code's signature line on, itqan without haris) and status files
  that are stale, of an unknown schema or readable by others. It also shows the family settings file
  (`~/.claude/nexika/settings.json`: the role and the background-call consent). It exits 1 when
  something needs fixing.
- All of them share status files under `~/.claude/nexika/status/`, each `nexika.<plugin>/1`
  (see the [root README](../../README.md#status-files-how-the-plugins-talk-to-each-other)).

## Data

`~/.claude/nexika/mizan/` holds your settings and the gh/glab cache; `~/.claude/nexika/status/mizan/`
one small file per session (level, cost, device, tasks), removed after a week. All owner-only.
Nothing leaves your machine except the gh and glab reads you are already signed in to.

## Credits

The idea, the levels and the "save, then start fresh" flow come from Loai Elattar's own long
sessions. The status line fallback reads Claude Code's own status line JSON.

## Limits
- mizan only reads what the other plugins publish. A status file it can't use leaves that part out
  of the band without saying why; `/mizan:doctor` lists status files that are stale or unsafe.
- A damaged data file (cut short by a crash, a stray byte, a value of the wrong kind) is never an
  error: mizan skips the bad part or reads the file as empty, and the next save replaces it. What
  the damaged part held is not recovered.
