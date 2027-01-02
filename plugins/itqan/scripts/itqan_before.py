#!/usr/bin/env python3
"""The "before" run of itqan's proof (#482): the new tests, run before the change is written.

Plain functions, standard library only. itqan_proof.py runs the commands and saves the record.
Only paths of test files come in, never a command: the command is the project's own test check
(itqan_proof.detect), narrowed to those files. A project whose test command cannot be narrowed is
refused, because a failure of some other test would look like the new test failing.
"""
from __future__ import annotations

import hashlib
import json
import re
import shlex
from pathlib import Path

SCHEMA = "nexika.itqan.before/1"
TEST_PATH = re.compile(r"(?i)(?:^|/)(?:tests?|specs?|__tests__)/|(?:^|/)test_[^/]*$"
                       r"|[._-](?:test|spec)s?\.[^/.]+$")
NODE = re.compile(r"\.[cm]?[jt]sx?$")
NODE_RUNNERS = ("jest", "vitest", "mocha", "ava", "tap", "borp")
# flags of those runners that take their value as the next word
VALUE_FLAGS = {"--config", "-c", "--require", "-r", "--import", "--loader", "--reporter", "-R", "--project",
               "--timeout", "-t", "--testTimeout", "--env", "--test-reporter"}
POSARGS = re.compile(r"\{posargs(?::[^}]*)?\}")
GO_TEST = re.compile(r"(?m)^func (Test\w*)\(")
# the run stopped before the test could check anything: an import, setup or build problem
SETUP = re.compile(r"ModuleNotFoundError|ImportError|SyntaxError|Cannot find (?:module|package)"
                   r"|ERR_MODULE_NOT_FOUND|Test suite failed to run|\[(?:build|setup) failed\]"
                   r"|could not compile|error\[E\d+\]|No tests? (?:files? )?found|no tests ran"
                   r"|no test target")
# pytest drops the reason from its summary when the line does not fit the terminal
WIDE = {"COLUMNS": "1000"}
PYTEST_FAILED = re.compile(r"\b[1-9]\d* failed\b")
PYTEST_ERRORS = re.compile(r"\b[1-9]\d* errors?\b")
PYTEST_LINE = re.compile(r"(?m)^FAILED .*$")


class Unsupported(Exception):
    """These tests cannot be run on their own here; the message says why."""


def test_files(root: Path, paths: list[str]) -> list[str]:
    """The paths as the project's own test files, relative to its root. Raises ValueError."""
    found = []
    for path in paths:
        full = (Path.cwd() / path).resolve()
        try:
            relative = full.relative_to(root.resolve()).as_posix()
        except ValueError:
            raise ValueError(f"{path} is outside the project") from None
        if not full.is_file():
            raise ValueError(f"{path} is not a file")
        if relative.startswith("-") or not TEST_PATH.search(relative):
            raise ValueError(f"{path} does not look like a test file")
        if relative not in found:
            found.append(relative)
    return found


def _stack(path: str) -> str:
    if path.endswith(".py"):
        return "python"
    if NODE.search(path):
        return "node"
    return {".go": "go", ".rs": "rust"}.get(Path(path).suffix, "")


def _runs_only_given_files(body: str) -> bool:
    """A package script that is one known test runner with no test paths of its own."""
    try:
        words = shlex.split(body)
    except ValueError:
        return False
    if re.search(r"[;&|<>`$]", body):
        return False
    while words and (words[0] == "cross-env" or re.fullmatch(r"\w+=.*", words[0])):
        words.pop(0)
    if words[:1] == ["node"] and "--test" in words:
        words = [w for w in words[1:] if w != "--test"]
    elif words and words[0] in NODE_RUNNERS:
        words = words[2:] if words[:2] == ["vitest", "run"] else words[1:]
    else:
        return False
    return not any(not w.startswith("-") and (i == 0 or words[i - 1] not in VALUE_FLAGS)
                   for i, w in enumerate(words))


def _python(check: dict, files: list[str]) -> list[str] | None:
    if check["name"] == "pytest":
        return [*check["argv"], *files]
    if check["name"].startswith("tox"):
        line = next((one for one in check["defined"].splitlines() if POSARGS.search(one)), "")
        rest = POSARGS.sub("", line).split()
        own_paths = [w for w in rest if w.rstrip("/") in ("test", "tests") or w.endswith(".py")]
        if "pytest" in line and not own_paths:
            return [*check["argv"], "--", *files]
    return None


def _node(check: dict, files: list[str]) -> list[str] | None:
    if check["argv"][0] not in ("npm", "pnpm", "yarn") or not _runs_only_given_files(check["defined"]):
        return None
    return [*check["argv"], *(["--"] if check["argv"][0] == "npm" else []), *files]


def _go(root: Path, check: dict, files: list[str]) -> list[str] | None:
    texts = [(root / f).read_text(encoding="utf-8", errors="replace") for f in files]
    names = [name for text in texts for name in GO_TEST.findall(text)]
    if check["name"] != "go test" or not names:
        return None
    folders = sorted({f"./{Path(f).parent.as_posix()}" for f in files})
    return ["go", "test", "-count=1", "-run", f"^({'|'.join(names)})$", *folders]


def _rust(check: dict, files: list[str]) -> list[str] | None:
    if check["name"] != "cargo test" or not all(re.fullmatch(r"tests/[\w-]+\.rs", f) for f in files):
        return None
    return [*check["argv"], *(word for f in files for word in ("--test", Path(f).stem))]


def commands(root: Path, checks: list[dict], files: list[str]) -> list[dict]:
    """The project's own test checks narrowed to these files, one per language. Raises Unsupported."""
    groups: dict[str, list[str]] = {}
    for path in files:
        groups.setdefault(_stack(path), []).append(path)
    narrowed = []
    for stack, group in groups.items():
        build = {"python": _python, "node": _node, "rust": _rust,
                 "go": lambda check, some: _go(root, check, some)}.get(stack)
        for check in checks if build else []:
            argv = build(check, group) if check["kind"] == "tests" else None
            if argv:
                narrowed.append({"name": check["name"], "kind": "tests", "argv": argv})
                break
        else:
            raise Unsupported(f"itqan found no test command here that can run only {', '.join(group)}")
    return narrowed


def _reason(line: str) -> str:
    """Why pytest says a test failed, without the test's own name: a name may hold "ImportError"."""
    if "] - " in line:
        return line.rpartition("] - ")[2]
    name, _, reason = line.partition(" - ")
    return "" if "[" in name else reason  # a " - " inside the [parameters] starts no reason


def outcome(code: int, output: str) -> str:
    """passed, failed (a test ran and failed), error (stopped before any assertion) or timeout."""
    if code == 0:
        return "passed"
    if code == 124:
        return "timeout"
    if code in (126, 127):
        return "error"
    lines = PYTEST_LINE.findall(output)
    if PYTEST_FAILED.search(output) and lines:
        return "error" if all(SETUP.search(_reason(line)) for line in lines) else "failed"
    if SETUP.search(output) or (PYTEST_ERRORS.search(output) and not PYTEST_FAILED.search(output)):
        return "error"
    return "failed"


def worst(statuses: list[str]) -> str:
    """One status for several runs: a run that proves nothing is not hidden by one that failed."""
    return next((s for s in ("timeout", "error", "passed") if s in statuses), "failed")


def digest(path: Path) -> str:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return ""


def load(path: Path, branch: str) -> dict:
    """The saved "before" record of this branch, or {} when there is none or it has another shape."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict) or data.get("schema") != SCHEMA or data.get("branch") != branch:
        return {}
    tests, run = data.get("tests"), data.get("run")
    if not isinstance(tests, dict) or not tests or not isinstance(run, dict) or not run.get("status"):
        return {}
    return data


def verdict(before: str, after: str, changed: list[str]) -> str:
    """What the two runs show together. Only "shown" is a clean before/after."""
    if after and after != "passed":
        return "still_failing"
    if changed:
        return "changed"
    if before == "passed":
        return "not_shown"
    if not after:
        return "not_rerun"
    return "shown" if before == "failed" else "unclear"
