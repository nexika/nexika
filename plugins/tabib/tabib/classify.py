"""What kind of failure it is: code, matrix (one Python, one OS), flaky, infra, setup or dependency.

Each kind comes with its evidence, and a confidence: high when the evidence settles it (the same
commit passed in another run, or every failing test passed in another run of the same commit),
medium when a strong sign points to it, low otherwise.
"""
from __future__ import annotations

import re

# Most specific first: a runner shutdown or a kill explains a timeout or a cancel printed after it.
INFRA = ("runner", "oom", "timeout", "rate_limit", "network", "download", "cancelled")
PARAMS = re.compile(r"^(.*?)\s*\((.*)\)\s*$")


def matrix_parts(name: str) -> tuple[str, tuple[str, ...]]:
    """'test (py3.10, ubuntu-latest)' -> ('test', ('py3.10', 'ubuntu-latest'))."""
    m = PARAMS.match(name or "")
    if not m:
        return name or "", ()
    return m.group(1), tuple(p.strip() for p in m.group(2).split(",") if p.strip())


def _matrix_groups(jobs: list[dict]) -> dict[str, dict[str, list[tuple[str, ...]]]]:
    """Matrix jobs by their base name, split into failed and passed parameter sets."""
    groups: dict[str, dict[str, list[tuple[str, ...]]]] = {}
    for job in jobs:
        base, params = matrix_parts(job.get("name", ""))
        if not params:
            continue
        side = "failed" if job.get("conclusion") in ("failure", "failed", "timed_out") else (
            "passed" if job.get("conclusion") in ("success", "passed") else "")
        if side:
            groups.setdefault(base, {"failed": [], "passed": []})[side].append(params)
    return groups


def matrix_only(jobs: list[dict]) -> str:
    """The matrix value only the failed jobs have, when siblings of the same job passed: 'py3.10'.

    With one failed job every value it has looks like the cause, so a single job counts only when
    exactly one of its values is missing from the jobs that passed; otherwise two or more failed
    jobs must share the value.
    """
    for sides in _matrix_groups(jobs).values():
        if not sides["failed"] or not sides["passed"]:
            continue
        failed_values = set.intersection(*(set(p) for p in sides["failed"]))
        passed_values = set().union(*(set(p) for p in sides["passed"]))
        only = sorted(failed_values - passed_values)
        if len(sides["failed"]) == 1 and len(only) != 1:
            continue
        if only:
            return ", ".join(only)
    return ""


# A matrix value that names where the code runs: a version, a system, a toolchain or a runtime. Not one that
# names a part of the project ("examples", ".") or which checks a job runs ("advisories"): a failure there is
# the code's, wherever it runs (#463).
ENVIRONMENT = re.compile(r"(?i)\d|windows|ubuntu|linux|macos|darwin|"
                         r"\b(?:win|mac|stable|beta|nightly|msrv|latest|lts|minimal|oldest|pypy|node|python|jdk|"
                         r"java|ruby|php|deno|bun|go|rust|gcc|clang|msvc|musl|gnu)\b")


def environment(value: str) -> bool:
    """Whether a matrix value (or 'a, b') names where the code runs, not a part of it."""
    return any(ENVIRONMENT.search(part) for part in value.split(", "))


def where_it_fails(jobs: list[dict], only: str, failures: list[dict]) -> bool:
    """Whether the matrix value `only` names where the failures happen (#472): it names an environment, the
    values its passing siblings have instead name environments too (not 'Analyze (actions)' beside
    'Analyze (java)': which part a job checks), and the failures were read in the jobs that have it."""
    if not environment(only):
        return False
    values = set(only.split(", "))
    for base, sides in _matrix_groups(jobs).items():
        if not sides["passed"] or not any(values <= set(p) for p in sides["failed"]):
            continue
        shared = set.intersection(*(set(p) for p in sides["failed"]))
        instead = set().union(*(set(p) for p in sides["passed"])) - shared
        if not all(environment(v) for v in instead):
            return False
        named = {j.get("name") for j in jobs if matrix_parts(j.get("name", ""))[0] == base
                 and values <= set(matrix_parts(j.get("name", ""))[1])}
        placed = {f.get("job") for f in failures if f.get("job")}
        return not placed or bool(placed & named)
    return False


def one_matrix_job(jobs: list[dict]) -> bool:
    """Exactly one job of a matrix failed while its siblings passed: a weak sign either way."""
    groups = [g for g in _matrix_groups(jobs).values() if g["failed"]]
    return len(groups) == 1 and len(groups[0]["failed"]) == 1 and bool(groups[0]["passed"])


OS_FAMILY = re.compile(r"(?i)windows|ubuntu|linux|macos")


def _os(name: str) -> str:
    m = OS_FAMILY.search(" ".join(matrix_parts(name)[1]))
    return {"ubuntu": "linux"}.get(m.group(0).lower(), m.group(0).lower()) if m else ""


def fails_on_base(jobs: list[dict], base: list[dict]) -> list[str]:
    """Base-branch runs where the same job, on the same OS family, failed too: '29181739141 (test (3.13,
    windows-latest))' (#175)."""
    failed = [j["name"] for j in jobs if j.get("conclusion") in ("failure", "failed")]
    if len(failed) != 1 or not _os(failed[0]):
        return []
    name, family = matrix_parts(failed[0])[0], _os(failed[0])
    return [f"{b['id']} ({job})" for b in base for job in b.get("jobs") or []
            if matrix_parts(job)[0] == name and _os(job) == family][:3]


def raised_upstream(failures: list[dict], upstream: list[dict]) -> dict:
    """The dependency every failure comes from, when each one is a warning raised inside a dependency's
    code in its own job (pytest turns warnings into errors): {} otherwise."""
    if not failures or not upstream:
        return {}
    first = {}
    for f in failures:
        here = [u for u in upstream if u.get("job") == f.get("job")
                and (f.get("message") or "").startswith(u["warning"] + ":")]
        if not here:
            return {}
        first = first or here[0]
    return first


# A branch that only updates dependencies: Dependabot's and Renovate's.
DEPENDENCY_BRANCH = re.compile(r"^(?:dependabot/(?:npm_and_yarn|npm)/|renovate/)")


def crashed_in_dependency(failures: list[dict], raised: list[dict]) -> dict:
    """The first crash inside a dependency's code, when every failing job has one (#261): {} otherwise."""
    jobs = {r.get("job") for r in raised}
    if not raised or any(f.get("job") not in jobs for f in failures):
        return {}
    return raised[0]


# The jobs GitHub runs for Copilot's code review and coding agent ("copilot-pull-request-reviewer").
COPILOT_JOB = re.compile(r"(?i)^copilot\b")
# A failure placed in a dependency's own files: "node_modules/@scope/name/dist/x.js:41" (#463).
DEPENDENCY_FILE = re.compile(r"(?:^|/)(?:node_modules|site-packages|dist-packages)/((?:@[\w.-]+/)?[\w.-]+)/")


def placed_in_dependency(failures: list[dict]) -> str:
    """The dependency every failure is placed in (a build error in its file), else ''."""
    found = [DEPENDENCY_FILE.search(f.get("file") or "") for f in failures]
    return found[0].group(1) if found and all(found) else ""


# A request to a live service that answered with a transient error: "POST https://gitlab.com/...: 503" (#463).
# Only 5xx, 408, 409 and 429: a 400, 401, 404 or 422 is usually the project's own bug, never flaky.
# Not a local server (localhost, an IP address): a test's own server is the code under test.
LIVE_SERVICE = re.compile(r"\b(?:GET|POST|PUT|PATCH|DELETE) https?://(?!localhost\b)[\w-]+(?:\.[\w-]+)*\.[a-z]{2,}"
                          r"(?::\d+)?/\S*: (?:5\d\d|408|409|429)\b")


MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
# 'Tue, 06 Oct 2026 21:22:43 GMT' (an HTTP date) or '2026-10-06T21:22:43.123Z' (ISO 8601).
TIMESTAMP = re.compile(
    r"\b(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun), (?P<d>\d{1,2})[ -](?P<mon>" + "|".join(MONTHS) +
    r")[ -](?P<y>\d{4}) (?P<H>\d{2}):(?P<M>\d{2}):(?P<S>\d{2}) GMT\b"
    r"|\b(?P<iy>\d{4})-(?P<im>\d{2})-(?P<id>\d{2})[T ](?P<iH>\d{2}):(?P<iM>\d{2}):(?P<iS>\d{2})"
    r"(?P<frac>\.\d+)?(?P<tz>Z|[+-]\d{2}:?\d{2}\b)?")
QUOTED = re.compile(r"\"([^\"]*)\"|'([^']*)'|`([^`]*)`")
# What stands between the two sides of a comparison: '==', 'to equal', ', got'.
COMPARED = re.compile(r"(?i)^[\s,:'\"`]*(?:!==|===|!=|==|<|>|to (?:deeply |strictly )?(?:equal|eql|be)|"
                      r"(?:but )?got|vs\.?|does not equal|is not)[\s,:'\"`]*$")


def _when(m: re.Match):
    """The moment a TIMESTAMP match names, or None when it cannot be read."""
    from datetime import datetime, timedelta, timezone
    try:
        if m.group("y"):
            return datetime(int(m["y"]), MONTHS.index(m["mon"]) + 1, int(m["d"]), int(m["H"]), int(m["M"]),
                            int(m["S"]), tzinfo=timezone.utc)
        when = datetime(int(m["iy"]), int(m["im"]), int(m["id"]), int(m["iH"]), int(m["iM"]), int(m["iS"]))
        when += timedelta(seconds=float(m["frac"] or 0))
        tz = m["tz"]
        if not tz:
            return when
        if tz == "Z":
            return when.replace(tzinfo=timezone.utc)
        hours, minutes = int(tz[1:3]), int(tz[-2:])
        sign = -1 if tz[0] == "-" else 1
        return when.replace(tzinfo=timezone(sign * timedelta(hours=hours, minutes=minutes)))
    except ValueError:
        return None


def _sides(message: str) -> list[str]:
    """The two things a failure message compares, when both hold a time: two quoted strings, or two bare
    times with only a comparison ('==', 'to equal', ', got') between them."""
    quoted = [next(g for g in m.groups() if g is not None) for m in QUOTED.finditer(message)]
    quoted = [q for q in quoted if TIMESTAMP.search(q)]
    if len(quoted) == 2:
        return quoted
    times = list(TIMESTAMP.finditer(message))
    if len(times) == 2 and COMPARED.match(message[times[0].end():times[1].start()]):
        return [times[0].group(0), times[1].group(0)]
    return []


def clock_race(message: str) -> int:
    """Seconds apart (1 or 2) when a failure compares two things that differ only in a time one or two
    seconds off: the test and the code read the clock a moment apart (#366). 0 otherwise: an hour off is a
    time zone, and a difference beside the time is a real one."""
    if not message or len(message) > 2000:
        return 0
    sides = _sides(message)
    if len(sides) != 2 or TIMESTAMP.sub("\0", sides[0]) != TIMESTAMP.sub("\0", sides[1]):
        return 0
    a, b = (list(TIMESTAMP.finditer(side)) for side in sides)   # as many in each: the sides match
    gaps = []
    for x, y in zip(a, b, strict=True):
        first, second = _when(x), _when(y)
        if first is None or second is None or (first.tzinfo is None) != (second.tzinfo is None):
            return 0
        gaps.append(abs((second - first).total_seconds()))
    if not gaps or max(gaps) == 0 or max(gaps) > 2.5:
        return 0
    return max(1, round(max(gaps)))


def classify(facts: dict) -> dict:
    """{kind, detail, confidence, evidence} from what triage found."""
    failures = facts.get("failures") or []
    # When a job failed, GitHub cancels its matrix siblings (fail-fast): their "canceled" says
    # nothing about why the run failed.
    a_job_failed = any(j.get("conclusion") == "failure" for j in facts.get("jobs") or [])
    signals = {s["kind"]: s["line"] for s in facts.get("signals") or []
               if not (s["kind"] == "cancelled" and a_job_failed)}
    evidence: list[str] = []
    if facts.get("no_jobs"):
        # Only what tabib can see: no guessed cause (#263, the maintainer's decision).
        evidence.append("The CI run has no jobs or logs, so there is nothing to diagnose.")
        if facts.get("event"):
            evidence.append(f"Event: {facts['event']}.")
        if facts.get("from_fork"):
            evidence.append("The run is for a pull request from a fork.")
        evidence.append(f"Run page: {facts.get('url') or '-'}")
        return {"kind": "unknown", "detail": {"jobs": 0}, "confidence": "low", "evidence": evidence}
    if facts.get("log_gone"):
        evidence.append("The run's log has expired: GitHub keeps logs for about 90 days.")
        return {"kind": "unknown", "detail": {"log": "expired"}, "confidence": "low", "evidence": evidence}
    passed_same = facts.get("same_commit_passed")
    if passed_same and failures and all(f.get("framework") == "step" for f in failures):
        # A check the workflow wrote (a changelog line) does not flake: a label or setting changed (#172).
        evidence.append(f"The same commit passed in run {passed_same}, likely after a label or a setting "
                        "changed: the check itself does not flake.")
    elif passed_same:
        evidence.append(f"The same commit passed in run {passed_same}.")
        return {"kind": "flaky", "detail": {}, "confidence": "high", "evidence": evidence}
    flaky = {(f.get("job") or "", f["test"]): f for f in facts.get("flaky_tests") or []}
    flaky_notes = [f"{f['test']} failed and passed on the same commit (passed in "
                   f"{', '.join(f['passed'][:3])})" for f in flaky.values()]
    if failures and all((f.get("job") or "", f.get("test")) in flaky for f in failures):
        return {"kind": "flaky", "detail": {}, "confidence": "high", "evidence": flaky_notes[:5]}
    evidence += [f"Likely flaky, not the cause: {note}" for note in flaky_notes[:3]]
    if not failures and "setup" in signals:
        evidence.append(f"CI setup: {signals['setup']}")
        if "input" in signals:   # an input a new major version of an action dropped (#361)
            evidence.append(f"An action was given an input it does not know, so it ignored it: "
                            f"{signals['input']}")
        evidence.append("The workflow cannot work as written: a re-run fails the same way.")
        return {"kind": "setup", "detail": {}, "confidence": "medium", "evidence": evidence}
    if not failures and "refused" in signals:
        evidence.append(f"The link checker was refused, not sent to a missing page: {signals['refused']}")
        evidence.append("Every broken link it reports is a 403 or 429 from a site known to refuse link "
                        "checkers. A re-run fails the same way: accept 403 and 429 in the checker's "
                        "settings, or skip those sites.")
        return {"kind": "setup", "detail": {}, "confidence": "medium", "evidence": evidence}
    infra = [k for k in INFRA if k in signals]
    unhappy = [j for j in facts.get("jobs") or []
               if j.get("conclusion") not in ("success", "skipped", "neutral")]
    cancelled = bool(unhappy) and all(j.get("conclusion") == "cancelled" for j in unhappy)
    if not failures and not infra and cancelled:
        names = ", ".join(j["name"] for j in unhappy[:4])
        evidence.append(f"Every job that did not pass was cancelled: {names}")
        evidence.append("Nothing in the log says why; a newer run, a person or a limit usually cancels one.")
        return {"kind": "infra", "detail": {"signal": "cancelled"}, "confidence": "medium",
                "evidence": evidence}
    if not failures and infra:
        evidence += [f"{k}: {signals[k]}" for k in infra]
        return {"kind": "infra", "detail": {"signal": infra[0]}, "confidence": "medium", "evidence": evidence}
    own_run = facts.get("from_fork") is False or (
        facts.get("from_fork") is None and not str(facts.get("event") or "").startswith("pull_request"))
    no_permission = "auth" in signals and "not accessible by integration" in signals["auth"].lower()
    if not failures and ("rules" in signals or (no_permission and own_run)):
        # The repository's own run: its token lacks a permission, or a branch rule stops it (#262).
        evidence.append(f"The workflow's token cannot do this (permissions: or a branch rule): "
                        f"{signals.get('rules') or signals['auth']}")
        evidence.append("A re-run fails the same way: give the job the permission it needs, or change "
                        "the rule.")
        return {"kind": "setup", "detail": {}, "confidence": "medium", "evidence": evidence}
    if not failures and "auth" in signals:
        evidence.append(f"credentials: {signals['auth']}")
        if facts.get("event") == "pull_request" and facts.get("from_fork"):
            evidence.append("The pull request comes from a fork, which gets no repository secrets.")
        return {"kind": "infra", "detail": {"signal": "auth"}, "confidence": "medium", "evidence": evidence}
    upstream = raised_upstream(failures, facts.get("upstream") or [])
    if upstream:
        evidence.append(f"{upstream['warning']} raised inside {upstream['package']} ({upstream['place']}), "
                        f"not in the project's code: {upstream['message']}")
        evidence.append("Warnings are errors in this job: the dependency changed under the project "
                        "(a new release, or the version this job installs).")
        failed = sorted({f.get("job") or "" for f in failures} - {""})
        passed = [j for j in facts.get("jobs") or [] if j.get("conclusion") in ("success", "passed")]
        if failed and passed:
            evidence.append(f"Only the job{'s' if len(failed) > 1 else ''} "
                            f"{', '.join(repr(name) for name in failed[:3])} failed; the other jobs passed.")
        return {"kind": "dependency", "detail": {"package": upstream["package"]}, "confidence": "medium",
                "evidence": evidence}
    crashed = crashed_in_dependency(failures, facts.get("raised") or [])
    dependency_branch = bool(DEPENDENCY_BRANCH.match(facts.get("branch") or ""))
    if crashed and (facts.get("lock_changed") or dependency_branch):
        evidence.append(f"{crashed['error']} raised inside {crashed['package']} ({crashed['place']}), "
                        f"not in the project's code: {crashed['message']}")
        evidence.append("Dependency files changed since the last green run." if facts.get("lock_changed")
                        else f"The branch {facts.get('branch')} only updates dependencies (dependabot or "
                        "renovate).")
        return {"kind": "dependency", "detail": {"package": crashed["package"]}, "confidence": "medium",
                "evidence": evidence}
    in_dependency = placed_in_dependency(failures)
    if in_dependency and (facts.get("lock_changed") or dependency_branch):
        evidence += [f"{f['file']}:{f['line']}: {f['message']}" for f in failures[:3]]
        evidence.append(f"The error is in {in_dependency}'s own files, not in the project's.")
        evidence.append("Dependency files changed since the last green run." if facts.get("lock_changed")
                        else f"The branch {facts.get('branch')} only updates dependencies (dependabot or "
                        "renovate).")
        return {"kind": "dependency", "detail": {"package": in_dependency}, "confidence": "medium",
                "evidence": evidence}
    missing = facts.get("missing_modules") or []   # modules the project itself does not have
    if "dependency" in signals or missing or (facts.get("lock_changed") and any(
            "No module named" in f["message"] or "Cannot find module" in f["message"] for f in failures)):
        if "dependency" in signals:
            evidence.append(f"dependencies: {signals['dependency']}")
        if missing:
            evidence.append(f"No module named {missing[0]!r}, and the project has no module of that name: "
                            "is it in the requirements?")
        if facts.get("lock_changed"):
            evidence.append("Dependency files changed since the last green run.")
        return {"kind": "dependency", "detail": {"module": missing[0]} if missing else {},
                "confidence": "medium", "evidence": evidence}
    if failures and all(LIVE_SERVICE.search(f.get("message") or "") for f in failures):
        evidence += [f"{f['test'] or f['file']}: {f['message']}" for f in failures[:3]]
        evidence.append("Each failing test got an error from a live service, not from the code under test: "
                        "the service's state (left by another run), its availability or the network can "
                        "cause that. A re-run tells; if it fails the same way, read the request.")
        return {"kind": "flaky", "detail": {"service": True}, "confidence": "low", "evidence": evidence}
    only = matrix_only(facts.get("jobs") or [])
    what = failures[0]["kind"] if failures else ""
    timed_out = bool(failures) and all(f.get("timeout") for f in failures)
    if only and timed_out and one_matrix_job(facts.get("jobs") or []):
        # A test that only ran out of time in one job says little about its version: a slow runner or a race
        # is more likely, and "fails only on 22" sends the reader after a bug that is not there (#362).
        evidence += [f"{f['test'] or f['file']}: {f['message']}" for f in failures[:3]]
        evidence.append(f"Each failing test hit the test runner's own time limit, in one job only (the one "
                        f"with {only}); the same job passed with other values. A slow runner or a race is "
                        "more likely than a version difference: a re-run tells which.")
        return {"kind": "flaky", "detail": {"timeout": True, "value": only}, "confidence": "low",
                "evidence": evidence}
    races = [clock_race(f.get("message") or "") for f in failures]
    if failures and all(races) and one_matrix_job(facts.get("jobs") or []):
        # A time one or two seconds off, in one job of a matrix: the test and the code read the clock a
        # moment apart, across a second boundary. "A bug" sends the reader after one that is not there (#366).
        apart = max(races)
        evidence += [f"{f['test'] or f['file']}: {f['message']}" for f in failures[:3]]
        evidence.append(f"Each failing test compares two times {apart} second{'s' if apart > 1 else ''} "
                        "apart, and nothing else differs, in one job only; the same job passed with other "
                        "values. Likely a clock race: the test and the code read the clock a moment apart, "
                        "across a second boundary. A re-run tells.")
        return {"kind": "flaky", "detail": {"clock": True}, "confidence": "low", "evidence": evidence}
    if only and failures and where_it_fails(facts.get("jobs") or [], only, failures):   # not a cause (#255)
        evidence.append(f"Only the jobs with {only} failed; the same job passed with other values.")
        return {"kind": "matrix", "detail": {"value": only, "count": len(failures), "what": what},
                "confidence": "medium", "evidence": evidence}
    if failures:
        evidence += [f"{f['test'] or f['file']}: {f['message']}" for f in failures[:3]]
        if all(f.get("timeout") for f in failures):
            evidence.append("Each failing test hit the test runner's own time limit: a slow or hung test, "
                            "or a race; a re-run tells which.")
        if "segfault" in signals:
            evidence.append(f"The process crashed (a segmentation fault): {signals['segfault']}")
        # A test failing in N jobs is one failure, "in N jobs" (#175).
        count = len({(f.get("framework"), f.get("test")) if f.get("test") else
                     (f.get("framework"), f.get("file"), f.get("line")) for f in failures})
        in_jobs = len({f.get("job") or "" for f in failures})
        on_base = fails_on_base(facts.get("jobs") or [], facts.get("base_failures") or [])
        if on_base:
            evidence.append(f"Only one job failed, and the base branch fails the same job on the same "
                            f"system: run {', '.join(on_base)}. A job that fails at random, not this change.")
            return {"kind": "flaky", "detail": {}, "confidence": "medium", "evidence": evidence}
        if one_matrix_job(facts.get("jobs") or []):
            # One job of a matrix: a race in a test or a real platform difference; one run cannot say.
            evidence.append("Only one job of the matrix failed and nothing it alone has explains it; "
                            "a rerun tells a flaky test from a platform difference.")
            return {"kind": "code", "detail": {"count": count, "what": what, "jobs": 1},
                    "confidence": "low", "evidence": evidence}
        detail = {"count": count, "what": what, **({"jobs": in_jobs} if in_jobs > 1 else {})}
        return {"kind": "code", "detail": detail, "confidence": "medium", "evidence": evidence}
    if infra:
        evidence += [f"{k}: {signals[k]}" for k in infra]
        return {"kind": "infra", "detail": {"signal": infra[0]}, "confidence": "low", "evidence": evidence}
    copilot = [j["name"] for j in unhappy if COPILOT_JOB.match(j.get("name") or "")]
    if facts.get("event") == "dynamic" and copilot and len(copilot) == len(unhappy):
        # Copilot's code review and coding agent run in GitHub's dynamic workflows, with the default
        # branch's copilot-setup-steps: they run no test of the project, so with nothing found, their setup
        # broke (#463).
        evidence.append(f"Only Copilot's job failed ({', '.join(copilot[:2])}), in a workflow GitHub runs "
                        "for it, and no test or check of the project failed: its setup steps (the default "
                        "branch's copilot-setup-steps) likely do not work for this branch. A re-run fails "
                        "the same way.")
        evidence += [e for e in facts.get("errors") or []][:2]
        return {"kind": "setup", "detail": {}, "confidence": "low", "evidence": evidence}
    return {"kind": "unknown", "detail": {}, "confidence": "low",
            "evidence": [e for e in facts.get("errors") or []][:3]}
