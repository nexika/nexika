# amin benchmark

Did amin's releases of this repo follow amin's own rules? This benchmark checks every release Nexika made with
amin: whether each version is the one amin's rule gives for the change notes that release used, and whether every
merged pull request that changed a plugin reached a release with a change note. It runs offline in about a second.

```bash
python3 benchmarks/amin/bench.py                  # the report as Markdown
python3 benchmarks/amin/bench.py --json           # the same as JSON, with every release and PR
python3 benchmarks/amin/bench.py --check          # exit 1 if a release or PR the baseline found right is now wrong
python3 benchmarks/amin/bench.py --save-baseline  # after collecting again
python3 benchmarks/amin/collect.py                # collect the history again (needs git and gh)
```

## What it measures

- **Versions.** For each tag (`<plugin>-vX.Y.Z`, and `nexika-vX.Y.Z` for the whole repo), the notes that
  release used are the files the tagged commit deleted from `changelog.d/<plugin>/`. Their types give the
  version: amin's own `project.next_version` decides it from the plugin's previous tag, and `project.bump`
  from every note released with it for the whole repo, as `amin prepare --umbrella` does. A first release takes
  the version in its file and is not judged.
- **What the tag points at.** The version in `plugin.json` (or `pyproject.toml`) at the tagged commit, a
  CHANGELOG section for that version that names every numbered note it used, and a published GitHub Release.
- **Change notes.** Every commit on `main` after the first release, judged as `amin check-fragment` judges a
  pull request: the plugins it changed (`project.owner_of`, leaving out what `check._exempt` leaves out: the
  plugin's own CHANGELOG and `changelog.d/`), and for each one whether it added a note, carried the
  `no-changelog` label, or was a release. Then where each note went: into a release, deleted without a release
  (lost), or still waiting.
- **Triage.** How many of the labels triage proposed were applied unchanged. This needs a record of the
  proposals; see below.

Each judgement calls amin's code on the stored facts, so this also tests that code: a change to amin's version
rule or note rule that disagrees with a past release fails `--check` and CI (`tests/test_amin_bench.py`).

## Results (29 Dec 2026, history up to `461d812`)

| Draft pass line (#391) | Result | |
|---|---|---|
| Over 10 releases | 45 versions judged: 58 tags from 6 release PRs (#17, #125, #341, #387, #459, #460), less 13 first releases | pass |
| No wrong version | 45 of 45 are the version amin's rule gives; all 58 tags match their version file, CHANGELOG section and GitHub Release | pass |
| No missing change note | 151 commits changed a plugin after the first release (237 commit and plugin pairs): 225 added a note, 12 carried `no-changelog`, 0 had neither. Of 335 notes, 334 were released, 1 waits for the next release, 0 were lost | pass |
| ≥ 80% of triage labels accepted unchanged | 0 proposals found | not measured |

Worth knowing:
- **The 12 `no-changelog` pairs are docs only**: #420 changed the README of 11 plugins, #435 lawha's README and
  DESIGN.md. #420 also changed lawha's code, and it added a lawha note for it. The label skips the check for
  the whole PR, though, so a labelled PR could change code in another plugin with no note and CI would pass.
- **barq 0.1.0 and prof 0.1.0 used no note.** Their first CHANGELOG sections were written without one. A first
  release is not judged, and `amin prepare` today refuses a release with no notes.
- **Before the first release** (#17), 6 of 21 commit and plugin pairs had no note: the initial commit and #1,
  #2, #3, #4, #9. The first release's notes were written from that history, as amin's first-release flow does.
- Only `added`, `changed`, `fixed` and `security` notes were ever released. No `breaking`, `removed` or
  `deprecated` note was, so those parts of the rule (and 0.x's "breaking is a minor bump") are not tested by
  this history.
- #440 was merged into another branch, not `main`; its change reached `main` through a later PR, which is counted.

## Triage: not measured

amin keeps no record of what `/amin:triage` proposed: the skill shows a table, asks, and applies what the person
approves, and amin keeps no state of its own. The collector looked in three places:

| Where | Found |
|---|---|
| `~/.claude/nexika/amin` (a log folder) | does not exist |
| triage logs in the repo | none |
| 157 Claude Code session transcripts on the maintainer's machine | 0 runs of `/amin:triage` or `amin triage` |
| this repo's issues | 268 issues, 6 without labels. 667 labels were put on when the issue was opened, 7 later, 13 taken off. Nothing records who proposed them |

So the triage half of the pass line cannot be measured from what exists. Measuring it needs both a record of
each proposal and what was applied (a new file amin writes, a maintainer decision) and real triage runs: 20
proposals at least, the minimum this benchmark sets before it reports a rate. On 29 Dec 2026 the maintainer
chose not to add that record, so the triage half stays unmeasured.

## Limits

- **amin judged its own work.** `amin prepare` computed these versions and refuses a version below what the
  notes need, and CI runs `amin check-fragment` on every PR. So 45/45 and 0 missing mostly confirm that nobody
  went around amin (a hand edit, `--allow-lower`, a higher version than needed, a push to `main` without a PR).
  It would catch those, and a later change to amin's rules that disagrees with the past.
- **A note's type is taken as true.** A behaviour change filed as `fixed` gets a patch bump and counts as
  right here. Whether each note has the right type needs a person reading the PRs.
- One repo, one maintainer, 6 release PRs in under three months, all on 0.x versions.
- The history is a snapshot: `collect.py` reads `origin/main`, its tags and GitHub; run it again to add later
  releases, then `--save-baseline`.
