#!/usr/bin/env python3
"""itqan planted bugs (#483): do the project's tests notice when the changed code is wrong?

  itqan_planted.py EDITS.json [--tests TEST_FILE...] [--max 10] [--minutes 10] [--timeout SECONDS]

EDITS.json is a list of small edits Claude proposes on the changed code: {"file", "old", "new"}, exact
text that occurs once. Each edit is made alone in a temporary copy, never in the working tree, and the
test command itqan detected runs there. An edit ends as caught, survived, invalid, timeout or not run.

Two runs come first. The tests must pass on the unedited copy. Then they must fail with the edited
files broken on purpose: if they still pass, they do not load the files from the copy (nothing covers
them, or the package is installed from elsewhere), and every planted bug would seem to survive.

The result is saved beside the project's proofs, and itqan_proof.py shows it. Standard library only.
"""
from __future__ import annotations

import argparse
import contextlib
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import itqan_before  # noqa: E402
import itqan_proof  # noqa: E402

SCHEMA = "nexika.itqan.planted/1"
BROKEN = "\n)]} itqan: broken on purpose {[(\n"
LIMITS = ("This counts only the bugs that were planted, not the ones nobody thought of. Claude picked them, "
          "so the count is not comparable between projects. The copy is not a sandbox: the tests ran with "
          "your permissions.")


class Stop(Exception):
    """Nothing can be measured here; the message says why."""


def _lines(root: Path, *args: str) -> list[str]:
    done = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, timeout=30, check=False)
    return [line for line in done.stdout.split("\0") if line] if done.returncode == 0 else []


def changed_files(root: Path) -> set[str]:
    """Files this branch changed: since it left the default branch, uncommitted and untracked ones too."""
    bases = ("origin/HEAD", "origin/main", "origin/master", "main", "master")
    found = (itqan_proof._git(root, "merge-base", "HEAD", name) for name in bases)
    base = next((commit for commit in found if commit), "HEAD")
    return {*_lines(root, "diff", "--name-only", "--relative", "-z", base),
            *_lines(root, "ls-files", "-o", "--exclude-standard", "-z")}


def refusal(root: Path, edit, changed: set[str]) -> str:
    """Why this edit cannot be planted, or ""."""
    if not isinstance(edit, dict) or not all(isinstance(edit.get(k), str) for k in ("file", "old", "new")) \
            or not edit["old"]:
        return 'needs "file", "old" and "new", as text'
    if edit["file"] not in changed or not (root / edit["file"]).is_file():
        return "the file is not changed on this branch"
    if itqan_before.TEST_PATH.search(edit["file"]):
        return "the file is a test"
    if edit["old"] == edit["new"]:
        return "the edit changes nothing"
    count = _read(root / edit["file"]).count(edit["old"])
    return "" if count == 1 else f"the old text occurs {count} times in the file, not once"


def _read(path: Path) -> str:
    with open(path, encoding="utf-8", errors="surrogateescape", newline="") as fh:
        return fh.read()


def _write(path: Path, text: str) -> None:
    with open(path, "w", encoding="utf-8", errors="surrogateescape", newline="") as fh:
        fh.write(text)


@contextlib.contextmanager
def copy_of(root: Path):
    """A temporary copy of the project's files (ignored ones left out), removed at the end."""
    folder = Path(tempfile.mkdtemp(prefix="itqan-planted-"))
    try:
        for name in _lines(root, "ls-files", "-c", "-o", "--exclude-standard", "-z"):
            source, target = root / name, folder / name
            if source.is_file():
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, target)
        if (root / "node_modules").is_dir() and not (folder / "node_modules").exists():
            (folder / "node_modules").symlink_to(root / "node_modules", target_is_directory=True)
        yield folder
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def run_in(folder: Path, checks: list[dict], timeout: float) -> tuple[str, list[str]]:
    """(outcome, last lines) of the test commands in the copy; stops at the first that does not pass."""
    # The copy comes first on Python's path, before an editable install of the same package. No .pyc
    # files: an edit of the same length within one second would otherwise run the old bytecode.
    python_path = [str(folder), str(folder / "src"), os.environ.get("PYTHONPATH", "")]
    env = {**os.environ, **itqan_before.WIDE, "PYTHONDONTWRITEBYTECODE": "1",
           "PYTHONPATH": os.pathsep.join(part for part in python_path if part)}
    for check in checks:
        try:
            run = subprocess.Popen(check["argv"], cwd=folder, env=env, stdin=subprocess.DEVNULL, text=True,
                                   stdout=subprocess.PIPE, stderr=subprocess.STDOUT, errors="replace",
                                   start_new_session=True)
        except OSError as error:
            return "error", [str(error)]
        try:
            output = run.communicate(timeout=timeout)[0] or ""
        except subprocess.TimeoutExpired:
            return "timeout", [f"stopped after {timeout:g} s"]
        finally:
            _end(run)
        status = itqan_before.outcome(run.returncode, output)
        if status != "passed":
            last = [line for line in output.splitlines() if line.strip()][-8:]
            return status, [itqan_proof.redact(line)[:300] for line in last]
    return "passed", []


def _end(run: subprocess.Popen) -> None:
    """Stop the tests and everything they started."""
    if run.poll() is None:
        try:
            os.killpg(run.pid, signal.SIGKILL)
        except (OSError, AttributeError):
            run.kill()
        run.communicate()


@contextlib.contextmanager
def _stoppable():
    """Ctrl-C and SIGTERM leave through `finally`, so the copy is removed, whatever the parent process
    set (a shell starts background jobs with Ctrl-C ignored)."""
    def leave(signum, _frame):
        sys.exit(128 + signum)

    before = {}
    for one in (signal.SIGINT, signal.SIGTERM):
        try:
            before[one] = signal.signal(one, leave)
        except ValueError:
            pass  # not in the main thread
    try:
        yield
    finally:
        for one, handler in before.items():
            signal.signal(one, handler if handler is not None else signal.SIG_DFL)


def _commands(root: Path, tests: list[str]) -> list[dict]:
    checks = [c for c in itqan_proof.detect(root) if c["kind"] == "tests"]
    if tests:
        return itqan_before.commands(root, checks, itqan_before.test_files(root, tests))
    if not checks:
        raise Stop("itqan found no test command for this project")
    return checks


def plant(root: Path, edits: list, tests: list[str], most: int, minutes: float, timeout: float) -> dict:
    """Plant each edit alone in a copy and run the tests. Raises Stop when nothing can be measured."""
    checks = _commands(root, tests)
    changed = changed_files(root)
    planned = []
    for number, edit in enumerate(edits):
        why = refusal(root, edit, changed)
        one = {k: itqan_proof.redact(str(edit.get(k, "")))[:300] if isinstance(edit, dict) else ""
               for k in ("file", "old", "new")}
        planned.append({**one, "result": "invalid" if why else "not run",
                        "reason": why or ("past the cap on edits" if number >= most else "")})
    todo = [n for n, one in enumerate(planned) if one["result"] == "not run" and not one["reason"]]
    files = sorted({edits[n]["file"] for n in todo})
    with copy_of(root) as folder:
        if todo:
            start = time.monotonic()
            status, tail = run_in(folder, checks, timeout or 900)
            if status != "passed":
                raise Stop("the tests fail before any bug is planted:\n    " + "\n    ".join(tail))
            each = timeout or max(20.0, 3 * (time.monotonic() - start))
            originals = {name: _read(folder / name) for name in files}
            for name in files:
                _write(folder / name, originals[name] + BROKEN)
            if run_in(folder, checks, each)[0] == "passed":
                raise Stop("the tests do not load the changed files from the copy: they pass even with "
                           f"{', '.join(files)} broken on purpose")
            for name in files:
                _write(folder / name, originals[name])
            end = time.monotonic() + minutes * 60
            for n in todo:
                if time.monotonic() >= end:
                    planned[n]["reason"] = "the time was up"
                    continue
                edit, one = edits[n], planned[n]
                _write(folder / edit["file"], originals[edit["file"]].replace(edit["old"], edit["new"]))
                status, _tail = run_in(folder, checks, each)
                _write(folder / edit["file"], originals[edit["file"]])
                one["result"] = {"passed": "survived", "failed": "caught", "timeout": "timeout"}.get(
                    status, "invalid")
                if one["result"] == "invalid":
                    one["reason"] = "the tests stopped before any assertion (an import, setup or build error)"
    tests_now = itqan_before.test_files(root, tests) if tests else \
        [name for name in changed if itqan_before.TEST_PATH.search(name)]
    return {"schema": SCHEMA, "branch": itqan_proof._git(root, "rev-parse", "--abbrev-ref", "HEAD"),
            "edits": planned,
            "files": {name: itqan_before.digest(root / name) for name in sorted({*files, *tests_now})}}


def describe(saved: dict) -> str:
    results = [one["result"] for one in saved["edits"]]
    ran = [r for r in results if r in ("caught", "survived", "timeout")]
    out = [f"{results.count('caught')} of {len(ran)} planted bugs caught."]
    for name in ("survived", "timeout", "invalid", "not run"):
        for one in saved["edits"]:
            if one["result"] == name:
                out.append(f"  {name}: {one['file'] or '?'}: {one['old']!r} -> {one['new']!r}"
                           + (f" ({one['reason']})" if one["reason"] else ""))
    if "survived" in results:
        out.append("Read each survivor: it is a missing test, or an edit that changes nothing observable.")
    return "\n".join([*out, LIMITS])


def main(argv: list[str] | None = None) -> int:
    top = argparse.ArgumentParser(prog="itqan_planted.py", description="Do the tests catch planted bugs?")
    top.add_argument("edits", help='a JSON list of {"file", "old", "new"}')
    top.add_argument("--tests", nargs="+", default=[], metavar="TEST_FILE", help="run only these test files")
    top.add_argument("--max", type=int, default=10, help="plant at most this many edits (default 10)")
    top.add_argument("--minutes", type=float, default=10, help="start no new edit after this (default 10)")
    top.add_argument("--timeout", type=float, default=0,
                     help="seconds per test run (default: three times the first run, at least 20)")
    args = top.parse_args(argv)
    root = itqan_proof.project_root(Path.cwd())
    try:
        edits = json.loads(Path(args.edits).read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        print(f"The edits file cannot be read: {error}", file=sys.stderr)
        return 2
    if not isinstance(edits, list) or not edits:
        print('The edits file must be a JSON list of {"file", "old", "new"}.', file=sys.stderr)
        return 2
    try:
        with _stoppable():
            saved = plant(root, edits, args.tests, args.max, args.minutes, args.timeout)
    except (Stop, ValueError, itqan_before.Unsupported) as error:
        print(f"Nothing measured: {error}", file=sys.stderr)
        return 2
    itqan_proof._write(itqan_proof.proof_dir(root) / "planted.json", saved)
    print(describe(saved))
    return 0


if __name__ == "__main__":
    sys.exit(main())
