# tabib benchmark

When CI fails, does tabib name the right failing test, file and line, and the right kind of failure? This benchmark
checks tabib on 269 real failed CI runs from nineteen public projects on GitHub and GitLab, each with an answer
labelled by hand. It runs offline in under 20 seconds.

```bash
python3 benchmarks/tabib/bench.py                  # the report as Markdown
python3 benchmarks/tabib/bench.py --json           # the same as JSON, with every case
python3 benchmarks/tabib/bench.py --check          # exit 1 if a case the baseline got right is now wrong
python3 benchmarks/tabib/bench.py --save-baseline  # after adding cases, or after a change that gets more right
```

## What it measures

- **Kind**: how often tabib picks the labelled kind (code, matrix, flaky, infra, setup, dependency, unknown). The
  report includes a confusion table and lists the costly mistakes. "Flaky" or "infra" for a real bug sends the
  person to re-run instead of fixing. "Code" for infrastructure or a flaky failure sends them looking for a bug
  that is not there. Where two kinds are both fair, the label accepts either (for example
  `dependency`/`matrix` for a pin that excludes one Python).
- **Failures**: for runs with a labelled failure, whether tabib names every labelled failure with the right test,
  file and line (each one only when the label has it). For a check with no test or file, such as a pull request
  title check, the label gives a phrase of the check's own message instead. The report also counts runs where
  nothing failed in the code but tabib still names a failure (none today).
- **Cause**: for the 26 runs with a known fix (a fixing commit, or the change the label names), whether the
  triage's text names the place the fix touched (`expected.cause.points`): the file, package or setting.
- **Time** per triage on this machine, and **tokens**: tabib's triage makes no model call, so 0. The
  `tabib:diagnostician` agent (the model step of `/tabib:diagnose`) is not measured: it needs a model and the
  project's code, so this benchmark cannot run it offline.

Each case runs `diagnosis.triage`, tabib's own code, with its GitHub calls answered from the stored case (see
"What offline leaves out"). No code from the projects runs, nothing is fetched and no model is called.

## Unseen projects, second set (2026-12-29, tabib 0.5.0 with #463, #465)

#448's 50 runs stopped being unseen when #463 fixed tabib against them, so #465 collected a fresh set: 49 runs
from seven projects tabib was never fixed against, labelled blind before tabib ran on them. tabib was run once,
before any fix. The draft pass line is the same: the right kind for at least 90%, and no costly mistake.

| Unseen set, 49 runs | Result | 95% interval | Draft pass line |
|---|---|---|---|
| Right kind of failure | 1 = 2.0% | 0.4–10.7% | at least 90% |
| Right failing test, file and line | 2/34 = 5.9% | 1.6–19.1% | |
| Cause named, runs with a known fix | 0/19 | | |
| Costly mistakes | 4 | | 0 |

| Project | Forge, language | Runs | Kind right | Failures right | What tabib misses |
|---|---|---|---|---|---|
| google/gson | GitHub, Java (Maven) | 8 | 0 | 0/8 | Maven's `[ERROR] File.java:[324,41]` compile errors: all `unknown` |
| square/okhttp | GitHub, Kotlin (Gradle) | 8 | 0 | 0/7 | Gradle and JUnit failures; two 6-hour timeouts are `infra` where the labels say a hang the change brought (`code`) |
| sinatra/sinatra | GitHub, Ruby | 8 | 0 | 0/6 | minitest failures; a native gem that fails to build on one Ruby is `code`, labelled `dependency`/`matrix` |
| composer/composer | GitHub, PHP | 8 | 0 | 0/5 | PHP parse errors, PHPStan, PHPUnit, and HTTP 429 from GitHub: all `unknown` |
| fmtlib/fmt | GitHub, C++ | 1 | 0 | 0/1 | gcc's `-Werror` errors in a new 32-bit job |
| gnutls/gnutls | GitLab, C | 8 | 0 | 0/2 | a self-hosted runner's clock ("Check your system clock"), job time limits: all `unknown` |
| graphviz/graphviz | GitLab, C | 8 | 1 | 2/5 | Windows runners that stop with no error, a cut-off clone, a flaky ASan crash called `code` |

The costly mistakes are okhttp 51905530397 and 51850536880 (`infra` for timeouts the labels call a hang from the
change, both labelled with an `uncertain` note), sinatra 51222701785 (`infra` for a dependency change that broke
tests) and graphviz 3251785272 (`code` for a crash the label calls flaky, also a judgement).

**The result is worse than #448's 24%.** The new set leans on languages tabib has no reader for (Java, Kotlin,
Ruby, PHP, C) and on infrastructure failures written in words tabib does not know. After #463, tabib fits the
twelve projects it was fixed against (96% on #448's runs), and that does not carry over to new ecosystems.

How the set was made:
- The eight projects were chosen before any run was read, for languages and CI tools the earlier sets lack. Each
  gave its 8 newest failed runs that still had a log (fmt had a log for only 1 of 32).
- **AutoMapper/AutoMapper was left out** (8 runs, labelled): its license is now the Reciprocal Public License 1.5
  with terms of access, so the maintainer chose not to store its logs. This was decided before tabib ran. The set
  is 49 runs, one short of the 50 #465 asked for.
- Labels were written by four agents blind to tabib. Notes worth knowing: AutoMapper's "Test Report" runs are
  `workflow_run` runs, whose commit is `main`; okhttp's repository was renamed to lysine-dev/okhttp, which made
  `collect.py` mark its own pushes as forks (fixed, and the 8 runs re-read from GitHub).
- #448's six projects now count as `trial`: tabib was fixed against them.

## Unseen projects, first set (2026-12-29, tabib 0.5.0, #448; fixed in #463)

tabib fails on projects it was never fixed against. #448 asked for at least 50 failed runs from such projects,
labelled by hand before tabib ran on them, with a draft pass line of the right kind for at least 90% and no costly
mistake. tabib 0.5.0 failed it. #463 then fixed tabib against these runs.

**These 50 runs are no longer unseen.** The "before" column is the honest estimate for a project tabib was never
fixed against. The "after" column is how well tabib fits runs it was fixed against, like the trial set. An honest
estimate again needs a fresh set of projects, collected with `collect.py`.

| Unseen set, 50 runs | Before: tabib 0.5.0 | 95% interval | After #463 | Draft pass line |
|---|---|---|---|---|
| Right kind of failure | 12 = 24.0% | 14.3–37.4% | 48 = 96.0% | at least 90% |
| Right failing test, file and line | 5/47 = 10.6% | 4.6–22.6% | 36/47 = 76.6% | |
| Cause named, runs with a known fix | 0/11 | | 6/11 | |
| Costly mistakes | 1 | | 1 | 0 |

| Project | Forge, language | Runs | Kind right, before → after | Failures right, before → after | What tabib reads since #463 |
|---|---|---|---|---|---|
| encode/httpx | GitHub, Python | 10 | 5 → 10 | 5/10 → 9/10 | `ruff format --diff`, coverage.py's `fail-under` with its table |
| prettier/prettier | GitHub, JS | 8 | 4 → 8 | 0/8 → 4/8 | esbuild's errors; one inside `node_modules` on a renovate branch is `dependency` |
| tokio-rs/axum | GitHub, Rust | 10 | 1 → 10 | 0/10 → 10/10 | rustc, clippy and rustdoc errors at their `-->` place, cargo-deny, `--locked`, cargo-sort, build scripts; a matrix value like `examples` is a part of the project, not a `matrix` failure |
| cli/cli | GitHub, Go | 2 | 0 → 2 | | a Copilot job that fails with nothing else failing is `setup` |
| fdroid/fdroidserver | GitLab, Python | 10 | 0 → 9 | 0/10 → 4/10 | GitLab's job traces, unittest's `FAIL:`/`ERROR:` blocks, pylint, pyflakes, black on GitLab's paths; a skipped test's `No module named` no longer counts |
| gitlab-org/cli | GitLab, Go | 10 | 2 → 9 | 0/9 → 9/9 | gotestsum with the race detector's stack, Go panics, golangci-lint, rumdl, commitlint; a test that got a 5xx, 408, 409 or 429 from a live service is `flaky` (low confidence) |

What is still missed, and why:
- **gitlab-org/cli 3241985982, kind `code`, labelled `flaky`: the one costly mistake.** Its test got
  `400 {message: Branch already exists}` from gitlab.com, and the same commit passed later. tabib counts only a
  5xx, 408, 409 or 429 from a live service as flaky (see the judgement calls below), so it calls this a bug.
- **fdroidserver 3145436503, kind `unknown`, failures missed.** The stored excerpt has the three tracebacks but
  not their `ERROR: test_...` headers, so tabib finds no test. The whole log has them. `collect.py` dropped them
  while shrinking: its "never drop" pattern expected `<TAB>ERROR: test_` and a GitLab trace has the time and the
  stream in between. #463 fixes the pattern for the next set; the stored excerpts stay as they were.
- **5 more fdroidserver runs, failures missed.** The labels give lines from the whole log
  (`test_scanner.py:182`, `test_lint.py:839`, `test_verify_binary.py:67` and `:109`) whose traceback frames the
  excerpts lost the same way, so tabib names the right tests with no line. Two labelled tests (`test_vendor`,
  `test_fastlane`) lost their `ERROR:` header, so tabib does not name them.
- **prettier, 4 runs, failures missed.** The label's second test, `import-phase.js > format[typescript]`, is not
  in the stored excerpts.
- **httpx 50620941518, failures missed.** The label names `tests/test_auth_core.py`, whose diff header is not in
  the stored excerpt; tabib names the other file, `tests/test_auth_digest.py`.

None of these labels looks wrong: each matches the run as its label describes it. The stored excerpts are
missing the lines, so these cases cannot be passed without changing the logs, which a fix must not do.

The judgement calls in #463, for the maintainer to confirm:
- **A test that got a transient error from a live service is `flaky`** (low confidence): only 5xx, 408, 409
  and 429. A request to `localhost` or an IP address is not counted. The first version counted every 4xx, to
  win gitlab-org/cli 3241985982, whose integration test got `400 {message: Branch already exists}` from
  gitlab.com and whose commit passed later. The maintainer chose to narrow it: a 400, 401, 404 or 422 is usually
  the project's own bug, and calling that flaky is a costly mistake. So that run is now a costly miss (`code`,
  labelled `flaky`), the one costly mistake in the "after" column.
- **A Copilot job that fails with no test or check failing is `setup`** (low confidence), for cli/cli's 2 runs,
  whose 4-line logs say nothing more. CodeQL's default setup also runs as a `dynamic` event, so the rule needs a
  job named `copilot...`, and fastify's CodeQL run stays `unknown`.
- **A matrix value must name an environment** (a version, a system, a toolchain or a runtime) to make a failure
  `matrix`. axum's `check (examples)` and `cargo-deny check (advisories)` name a part of the project or a check.

## Results (2026-10-10, tabib 0.3.0 with #360, #361, #362 and #366)

| | All 170 | Trial set (150) | Held-out set (20) |
|---|---|---|---|
| Kind right | 167 = 98.2% | 148 = 98.7% | 19 = 95.0% |
| Failures right (test, file and line) | 111/111 = 100% | 93/93 = 100% | 18/18 = 100% |
| Cause named, runs with a known fix | 25/26 = 96.2% | 25/26 | none labelled |
| Costly kind mistakes | 0 | 0 | 0 |
| Triage time on the stored excerpts, median / p95 / max | 21 / 98 / 327 ms | | |
| Triage time on the whole logs (not stored), median / p95 / max | 55 ms / 1.1 s / 6.0 s | | |
| Tokens | 0 | | |

Times depend on the machine and its load: the excerpt times were taken on a busy machine (three runs, the
fastest kept; a quiet one gave 15 / 72 / 240 ms with #359). The whole-log times were measured once, with #359,
on the trial's own copies of the logs; those logs are not stored here, so this benchmark does not re-run them.

| Project | Set | Runs | Kind right | Failures right |
|---|---|---|---|---|
| psf/black | trial | 40 | 40 | 22/22 |
| fastify/fastify | trial | 40 | 38 | 21/21 |
| pallets/flask | trial | 40 | 40 | 35/35 |
| flypythoncom/python | trial | 30 | 30 | 15/15 |
| pallets/click | held-out | 12 | 12 | 12/12 |
| expressjs/express | held-out | 8 | 7 | 6/6 |

How it got here, on the same 170 runs:

| | Kind right | Held-out kind right | Failures right | Cause named | Costly mistakes |
|---|---|---|---|---|---|
| First run (#359) | 156 = 91.8% | 12/20 | 105/111 | 21/26 | 1 |
| With #360, #361 and #362 | 165 = 97.1% | 17/20 | 111/111 | 25/26 | 2 |
| With #366 | 167 = 98.2% | 19/20 | 111/111 | 25/26 | 0 |

#362 removed the first run's costly mistake (a fastify test that timed out in one job, called `matrix`). #360
taught tabib mocha, which named express's failing tests but also made two flaky express runs `code` instead of
`unknown`: the two costly mistakes that #366 removes.

**Read the trial number with care.** tabib was fixed against the four trial projects during the two-week trial
(#53), so 99% there is how well it fits the logs it was tuned on. The held-out set was the honest estimate for a
new project when it was collected: click (Python, pytest, pre-commit, mypy) was 12/12 and express (mocha) 0/8.
Since then, #360, #361 and #366 were fixed against express's runs, so its 7/8 is no longer held out in the strict
sense. With 20 runs it was a small sample anyway; new held-out projects would make it a real one again.

What tabib gets wrong:
- **express, 1 run.** Coveralls finding nothing to report (35727627772) is `unknown`, where the label says
  `setup`.
- **fastify, 2 runs.** A CodeQL upload that failed with no message (34748583815) is `unknown`, where the label
  says `infra` (a judgement, low confidence). A backport bot's pull request title (31715822603) is `code`, where
  the label says `setup`.
- **Cause not named.** For fastify's version test (33853095623), the fix was in `fastify.js`, which the log
  never names.

## The cases

| File | Runs | Licence | Collected |
|---|---|---|---|
| `cases/black.json` | 40 | MIT | the trial (#53), from black's last 1000 failed runs, July to October 2026 |
| `cases/fastify.json` | 40 | MIT | the trial, from fastify's last 1000 failed runs, July to October 2026 |
| `cases/flask.json` | 40 | BSD-3-Clause | the trial, failed runs from May to October 2026 |
| `cases/flypython.json` | 30 | MIT (code), CC BY 4.0 (prose) | the trial, the Validate workflow, September and October 2026 |
| `cases/click.json` | 12 | BSD-3-Clause | 10 Oct 2026: the 12 newest failed runs with a log, none skipped |
| `cases/express.json` | 8 | MIT | 10 Oct 2026: the 8 newest failed runs with a log; 15 newer runs had no jobs and were skipped |
| `cases/httpx.json` | 10 | BSD-3-Clause | 29 Dec 2026, unseen: the 10 newest failed runs with a log, none skipped |
| `cases/prettier.json` | 8 | MIT | 29 Dec 2026, unseen: the newest of 40 failed runs; 32 had no log |
| `cases/axum.json` | 10 | MIT | 29 Dec 2026, unseen: the 10 newest failed runs with a log, none skipped |
| `cases/ghcli.json` | 2 | MIT | 29 Dec 2026, unseen: the newest of 40 failed runs; 38 had no log |
| `cases/fdroidserver.json` | 10 | AGPL-3.0-or-later | 29 Dec 2026, unseen (GitLab): the 10 newest failed pipelines with a log; 2 had none |
| `cases/glab.json` | 10 | MIT | 29 Dec 2026, unseen (GitLab): the 10 newest failed pipelines with a log, none skipped |
| `cases/gson.json` | 8 | Apache-2.0 | 29 Dec 2026, unseen (#465): the 8 newest failed runs with a log, none skipped |
| `cases/okhttp.json` | 8 | Apache-2.0 | 29 Dec 2026, unseen (#465): the 8 newest failed runs with a log, none skipped |
| `cases/sinatra.json` | 8 | MIT | 29 Dec 2026, unseen (#465): the 8 newest failed runs with a log; 4 had none |
| `cases/composer.json` | 8 | MIT | 29 Dec 2026, unseen (#465): the 8 newest failed runs with a log, none skipped |
| `cases/fmt.json` | 1 | MIT | 29 Dec 2026, unseen (#465): the newest of 32 failed runs; 31 had no log |
| `cases/gnutls.json` | 8 | GPL-3.0-or-later (LGPL-2.1-or-later library) | 29 Dec 2026, unseen (#465, GitLab): the 8 newest failed pipelines with a log |
| `cases/graphviz.json` | 8 | EPL-2.0 | 29 Dec 2026, unseen (#465, GitLab): the 8 newest failed pipelines with a log |

The projects of each unseen set were chosen before any of their runs was read, for languages and forges the
earlier sets do not cover. Each run in `skipped` is listed in its case file with the reason. #448's six projects
(httpx to glab) were unseen when collected and are `trial` since #463 fixed tabib against them.

By label: code 76, dependency 37, setup 30, infra 11, unknown 8 (runs with no jobs and no log), flaky 7, matrix 1
(as the first accepted kind). Several groups are near repeats of one cause (17 flask runs fail on the same Werkzeug
deprecation, 10 flypython runs on the same contourpy pin): they weigh the averages, so the per-project table matters
more than the total.

Each run in `cases/<project>.json` has:
- the run as GitHub lists it: `workflow`, `event`, `branch`, `sha`, `created` and every job with its conclusion;
- `log`: an excerpt of `gh run view --log-failed` in `logs/<project>/<run>.log` (none for a run with no jobs);
- `github`: what tabib would read from GitHub besides the log, where the trial recorded it. That is whether the
  run came from a fork, another run of the same commit that passed, and the base branch's failed runs of the same
  job (black's flaky Windows runs). Without it, tabib sees no history;
- `own_modules`: which missing module or crashing package belongs to the project (checked against the
  project's files when the case was collected), since the project's code is not stored;
- `expected`: the accepted kinds, the failures and, where known, the cause (a failure's `"line": 0` means the
  log names no line in that file, so tabib must name none); `label`: how it was decided; and
  `uncertain` where the label is a judgement.

### How each label was decided

By hand, from the log, the job list, the workflow file and, where one exists, the commit that fixed it. The trial
labels (#53) were checked again for this benchmark, and some changed. flypython's "config" is now `setup` (the
name tabib uses since #127). Two flypython runs that the trial called `dependency` also fail ruff in a second job,
so they accept `code` too. Failures are what the test runner or checker prints itself, up to three per run:
pytest's `FAILED` lines and `path:line` frames, mypy, ruff and eslint lines, pre-commit's hook id and the file in
its diff, a formatter's "would reformat", coverage tables, Node's `✖` and stack frames, mocha's numbered failures.

17 labels are judgements and say so in `uncertain`. The ones that change a kind:
- flaky by reading, with no re-run on record: fastify 31128098312 (two listen tests timed out in one job) and
  express 37533322411 and 34755690134 (a cookie's Expires one second off);
- infra or setup: fastify 30849839665 (a download site answering 403), fastify 34748583815 (a CodeQL upload that
  failed silently, low confidence), express 35727627772 (coveralls finding nothing to report), black 31070601941
  (a yum mirror);
- setup, not code: fastify 31715822603 (the backport bot's title, accepted after the workflow changed);
- code, though the line came from main: fastify 36454200650 and 36346607205.

### How the logs are stored

The whole logs are not stored; the excerpts are 4.7 MB (the test allows 5 MB, raised from 3.5 MB for #465).
Each log was:
1. redacted with the shared `secrets.redact` (common/secrets.py), the way tabib redacts a log before reading it;
2. cut to each step's first lines, the end of each failed step, and the lines near an error, a failed test or a
   signal;
3. for the few still over 60 KB, shrunk further by dropping blocks of lines. Lines that name a failure (a
   runner's summary line, a `path:line`, an error, a `✖`, a hook id, and the few lines after each) were never
   dropped, so a better parser would still find what a person reads. Since #465 `collect.py` keeps the first copy
   of a line every matrix job repeats, and does not count a compiler `warning:` or an include chain
   (`In file included from x.c:30`) as naming a failure: a warning that fails a build prints `error:` too.

An excerpt was kept only when tabib's triage of it equals its triage of the whole log: the same kind, detail,
confidence, failures (test, file, line and message), evidence, signals and errors. The test checks that every
stored log is free of anything `secrets.has_secret` finds, and stays small. Logs are untrusted text: tabib only
matches them against fixed patterns, and nothing here runs or follows them.

### What offline leaves out

- the last green run and the commits since it (no "suspects"), and the local re-run of the failing tests: both
  need the project's repository;
- GitHub history beyond what `github` records: for the black, flask, flypython, click and express runs, tabib does
  not know whether the same commit passed elsewhere;
- the diagnostician agent's cause, which needs a model. "Cause named" here only asks whether the triage's own
  text points at the fixed place.

## The guardrail

`tests/test_tabib_bench.py` runs the benchmark in CI and fails if any run that `baseline.json` lists as right (by
kind, or by failures) is now wrong, or if kind accuracy or failure accuracy drops below the baseline. The triage is
deterministic, so there is no measurement noise: a change that saves time or tokens must not lose a single case.
After a change that gets more right, or after adding cases, run `--save-baseline` and commit `baseline.json`
with the change. Time is reported, not checked: it depends on the machine.

To add cases, use `collect.py` (#448):

```bash
python3 benchmarks/tabib/collect.py fetch github OWNER/REPO NAME --runs 10 --raw DIR   # or: fetch gitlab GROUP/PROJECT
python3 benchmarks/tabib/collect.py build NAME --raw DIR --labels LABELS.json --license MIT --set unseen
```

`fetch` keeps the newest failed runs that have a log, with the whole logs, outside the repo. Label every run from
those logs before tabib runs on any of them. `build` redacts each log, cuts it as above, and drops blocks of
lines until it is under 20 KB, keeping every line that names a failure. It keeps an excerpt only when tabib's
triage of it equals its triage of the whole log. Prefer runs from projects tabib was not tuned on, and take them
newest first rather than choosing.

A GitLab case has `"provider": "gitlab"` and replays as a pipeline: each failed job's step is its stage, as
tabib's forge layer reads it. The unseen set's labels were written blind to tabib: each labeller read only the
logs, the CI files and the projects' history, and never ran or read tabib.
