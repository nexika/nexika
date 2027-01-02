#!/usr/bin/env python3
"""The "CI passed" check: green only when every other job of this run passed (#485).

It reads the jobs from GitHub's API, not `needs.*.result`: for a matrix job that never got a runner,
`needs` shows neither "failure" nor "cancelled", while the API says "cancelled".
Anything that is not a success fails, except a skip of a job listed in MAY_SKIP.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time

SELF = "CI passed"
# Jobs with an `if:` of their own in ci.yml, skipped on purpose for some events or changes.
MAY_SKIP = ("detect lawha engine changes", "lawha engine (build + browser tests)", "change notes")
TRIES = 6
WAIT_S = 5


def _others(jobs):
    return [job for job in jobs if job["name"] != SELF]


def problems(jobs) -> list[str]:
    """One line per job that keeps the run from being green."""
    others = _others(jobs)
    if not others:
        return ["GitHub listed no other jobs for this run"]
    found = []
    for job in others:
        result = job["conclusion"] if job["status"] == "completed" else job["status"]
        if result == "success" or (result == "skipped" and job["name"] in MAY_SKIP):
            continue
        found.append(f"{job['name']}: {result}")
    return found


def settled(fetch, sleep=time.sleep):
    """The jobs once all others are completed. The API can lag a few seconds behind the run."""
    jobs = fetch()
    for _ in range(TRIES - 1):
        if all(job["status"] == "completed" for job in _others(jobs)):
            break
        sleep(WAIT_S)
        jobs = fetch()
    return jobs


def fetch_jobs():
    env = os.environ
    path = (f"repos/{env['GITHUB_REPOSITORY']}/actions/runs/{env['GITHUB_RUN_ID']}"
            f"/attempts/{env['GITHUB_RUN_ATTEMPT']}/jobs?per_page=100")
    out = subprocess.run(["gh", "api", path], check=True, stdout=subprocess.PIPE, text=True).stdout
    return json.loads(out)["jobs"]


def main() -> int:
    jobs = settled(fetch_jobs)
    for job in _others(jobs):
        print(f"{job['conclusion'] or job['status']:<12} {job['name']}")
    found = problems(jobs)
    for line in found:
        print(f"::error::{line}")
    if found:
        print("Not every required job ran and passed. If one never got a runner, re-run the failed jobs.")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
