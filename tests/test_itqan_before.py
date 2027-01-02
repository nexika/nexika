"""itqan: the proof shows the new tests failing before the change, and says what nobody checked (#482)."""
from __future__ import annotations

import json
import sys

import pytest
from conftest import PLUGINS, _git

for folder in (PLUGINS / "itqan" / "scripts", PLUGINS / "mizan"):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))

import itqan_before  # noqa: E402
import itqan_proof  # noqa: E402
from mizan import render  # noqa: E402

TEST = "from calc import add\n\n\ndef test_add():\n    assert add(2, 2) == 4\n"
BROKEN = "def add(a, b):\n    return a - b\n"
# not the same length as BROKEN: Python would run the old bytecode when both are written in one second
FIXED = "def add(a, b):\n    return a + b  # fixed\n"


@pytest.fixture
def project(tmp_path, monkeypatch):
    root = tmp_path / "proj"
    (root / "tests").mkdir(parents=True)
    (root / "pyproject.toml").write_text(
        "[project]\nname = 'calc'\n[tool.pytest.ini_options]\npythonpath = ['.']\n")
    (root / "calc.py").write_text(BROKEN)
    (root / "tests" / "test_calc.py").write_text(TEST)
    _git(root, "init", "-q", "-b", "fix/add")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "start")
    monkeypatch.setenv("ITQAN_HOME", str(tmp_path / "itqan"))
    monkeypatch.chdir(root)
    monkeypatch.setattr(itqan_proof, "_python_tool", lambda _root, tool: [sys.executable, "-m", tool])
    return root


def _proof(root) -> dict:
    return json.loads((itqan_proof.proof_dir(root) / "latest.json").read_text())


def _words(proof, lang="en") -> str:
    return render.sections_text(render.proof_view(proof, lang))


def test_a_fix_shows_the_test_failing_before_and_passing_after(project, capsys):
    assert itqan_proof.main(["before", "tests/test_calc.py"]) == 0
    (project / "calc.py").write_text(FIXED)
    assert itqan_proof.main(["run", "--review", "approve"]) == 0
    shown = _proof(project)["before_after"]
    assert shown["verdict"] == "shown" and shown["tests"] == ["tests/test_calc.py"]
    assert shown["before"]["status"] == "failed" and shown["after"]["status"] == "passed"
    out = capsys.readouterr().out
    assert "before the change: failed" in out and "now: passed" in out
    words = _words(_proof(project))
    assert "Before the change: failed" in words and "Now: passed" in words


def test_a_test_edited_after_the_before_run_is_flagged(project, capsys):
    itqan_proof.main(["before", "tests/test_calc.py"])
    (project / "tests" / "test_calc.py").write_text(TEST.replace("== 4", "== 0"))
    itqan_proof.main(["run"])
    shown = _proof(project)["before_after"]
    assert shown["verdict"] == "changed" and shown["changed"] == ["tests/test_calc.py"]
    assert "changed after the \"before\" run: tests/test_calc.py" in capsys.readouterr().out
    assert "tests/test_calc.py" in _words(_proof(project)) and "changed after" in _words(_proof(project))


def test_a_deleted_test_counts_as_changed(project):
    itqan_proof.main(["before", "tests/test_calc.py"])
    (project / "tests" / "test_calc.py").unlink()
    itqan_proof.main(["run"])
    assert _proof(project)["before_after"]["verdict"] == "changed"


def test_a_test_that_passed_before_did_not_show_the_problem(project, capsys):
    (project / "calc.py").write_text(FIXED)
    assert itqan_proof.main(["before", "tests/test_calc.py"]) == 1
    assert "did not show the problem" in capsys.readouterr().out
    itqan_proof.main(["run"])
    assert _proof(project)["before_after"]["verdict"] == "not_shown"
    assert "did not show the problem" in _words(_proof(project))


def test_an_import_error_is_not_a_clean_failure(project, capsys):
    (project / "calc.py").unlink()
    assert itqan_proof.main(["before", "tests/test_calc.py"]) == 1
    assert "before any assertion" in capsys.readouterr().out
    (project / "calc.py").write_text(FIXED)
    itqan_proof.main(["run"])
    shown = _proof(project)["before_after"]
    assert shown["before"]["status"] == "error" and shown["verdict"] == "unclear"


@pytest.mark.parametrize("body, status", [("assert add(2, 2) == 4", "failed"), ("import not_there", "error")])
def test_a_long_test_name_does_not_hide_why_it_failed(project, body, status):
    (project / "tests" / "test_calc.py").write_text(
        "import pytest\nfrom calc import add\n\n\n"
        f"@pytest.mark.parametrize('x', ['{'long ' * 30} - ImportError'])\ndef test_add(x):\n    {body}\n")
    itqan_proof.main(["before", "tests/test_calc.py"])
    record = json.loads((itqan_proof.proof_dir(project) / "before.json").read_text())
    assert record["run"]["status"] == status


def test_a_recorded_test_that_still_fails_fails_the_proof(project):
    itqan_proof.main(["before", "tests/test_calc.py"])
    assert itqan_proof.main(["run"]) == 1
    proof = _proof(project)
    assert proof["before_after"]["verdict"] == "still_failing" and not proof["summary"]["checks_passed"]


def test_a_missing_before_is_shown_and_does_not_fail_the_proof(project, capsys):
    (project / "calc.py").write_text(FIXED)
    assert itqan_proof.main(["run"]) == 0
    assert _proof(project)["before_after"] == {}
    assert "no test was recorded failing" in capsys.readouterr().out


def test_a_before_run_of_another_branch_is_not_used(project):
    itqan_proof.main(["before", "tests/test_calc.py"])
    _git(project, "switch", "-q", "-c", "feat/other")
    (project / "calc.py").write_text(FIXED)
    itqan_proof.main(["run"])
    assert _proof(project)["before_after"] == {}


def test_without_the_tests_kind_the_recorded_tests_are_not_run_again(project):
    itqan_proof.main(["before", "tests/test_calc.py"])
    itqan_proof.main(["run", "--only", "lint"])
    assert _proof(project)["before_after"]["verdict"] == "not_rerun"


@pytest.mark.parametrize("path", [
    "calc.py", "--version", "../outside/test_x.py", "tests/test_gone.py", "tests"])
def test_only_test_files_of_the_project_are_taken(project, path, capsys):
    outside = project.parent / "outside"
    outside.mkdir()
    (outside / "test_x.py").write_text(TEST)
    assert itqan_proof.main(["before", "--", path]) == 2
    assert not (itqan_proof.proof_dir(project) / "before.json").exists()


@pytest.mark.parametrize("bad", [
    "[]", "{", '{"schema": "other"}', '{"schema": "nexika.itqan.before/1", "tests": 3}'])
def test_an_odd_before_record_is_ignored(project, bad):
    (project / "calc.py").write_text(FIXED)
    itqan_proof.main(["run"])
    (itqan_proof.proof_dir(project) / "before.json").write_text(bad)
    assert itqan_proof.main(["run"]) == 0
    assert _proof(project)["before_after"] == {}


# ------------------------------------------------------------------ the command for each stack

def _check(name, argv, defined=""):
    return {"name": name, "kind": "tests", "argv": argv, "defined": defined}


@pytest.mark.parametrize("runner, body, argv", [
    ("npm", "jest", ["npm", "run", "test", "--", "test/a.test.js"]),
    ("pnpm", "vitest run --config vite.config.ts", ["pnpm", "run", "test", "test/a.test.js"]),
    ("yarn", "NODE_ENV=test node --test", ["yarn", "run", "test", "test/a.test.js"]),
])
def test_node_scripts_take_the_test_files(tmp_path, runner, body, argv):
    checks = [_check("test", [runner, "run", "test"], body)]
    assert [c["argv"] for c in itqan_before.commands(tmp_path, checks, ["test/a.test.js"])] == [argv]


@pytest.mark.parametrize("body", [
    "mocha 'test/**/*.js'", "npm run build && jest", "node --test test/", "./run.sh", "tap test/*.js"])
def test_a_script_that_would_run_other_tests_too_is_refused(tmp_path, body):
    with pytest.raises(itqan_before.Unsupported):
        itqan_before.commands(tmp_path, [_check("test", ["npm", "run", "test"], body)], ["test/a.test.js"])


def test_go_runs_only_the_tests_in_the_files(tmp_path):
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "a_test.go").write_text("func TestA(t *testing.T) {}\nfunc TestB(t *testing.T) {}\n")
    checks = [_check("go test", ["go", "test", "./..."])]
    assert [c["argv"] for c in itqan_before.commands(tmp_path, checks, ["pkg/a_test.go"])] == [
        ["go", "test", "-count=1", "-run", "^(TestA|TestB)$", "./pkg"]]


def test_cargo_and_tox(tmp_path):
    cargo = [_check("cargo test", ["cargo", "test", "--quiet"])]
    assert itqan_before.commands(tmp_path, cargo, ["tests/api.rs"])[0]["argv"] == [
        "cargo", "test", "--quiet", "--test", "api"]
    tox = [_check("tox -e py", ["tox", "-e", "py"], "pytest {posargs:tests}")]
    assert itqan_before.commands(tmp_path, tox, ["tests/test_a.py"])[0]["argv"] == [
        "tox", "-e", "py", "--", "tests/test_a.py"]
    with pytest.raises(itqan_before.Unsupported):
        itqan_before.commands(tmp_path, [_check("tox -e py", ["tox"], "pytest tests")], ["tests/test_a.py"])


@pytest.mark.parametrize("code, output, status", [
    (0, "3 passed", "passed"),
    (1, "FAILED tests/t.py::t - assert 1 == 2\n1 failed, 2 passed", "failed"),
    (1, "FAILED tests/t.py::t - ModuleNotFoundError: No module named 'x'\n1 failed", "error"),
    (1, "ERROR tests/t.py::t - fixture 'db' not found\n1 error", "error"),
    (1, "FAILED tests/t.py::a - ImportError\nFAILED tests/t.py::b - assert 1 == 2\n2 failed", "failed"),
    (2, "ERROR tests/t.py - ImportError\n1 error", "error"),
    (1, "FAILED tests/t.py::t[x - ImportError] - AssertionError: assert 1 == 2\n1 failed", "failed"),
    (1, "FAILED tests/t.py::t[x - ImportError]\n1 failed", "failed"),
    (1, "FAILED tests/t.py::test_ImportError_is_named - assert 1 == 2\n1 failed", "failed"),
    (5, "no tests ran", "error"),
    (1, "--- FAIL: TestA (0.00s)\nFAIL", "failed"),
    (1, "./a_test.go:3:2: undefined: Add\nFAIL pkg [build failed]", "error"),
    (1, "Error: Cannot find module './calc'", "error"),
    (1, "AssertionError: expected 1 to equal 2", "failed"),
    (124, "stopped after 5 s", "timeout"),
    (127, "not found", "error"),
])
def test_what_a_run_says(code, output, status):
    assert itqan_before.outcome(code, output) == status


def test_a_run_that_proves_nothing_is_not_hidden_by_one_that_failed():
    assert itqan_before.worst(["failed", "failed"]) == "failed"
    assert itqan_before.worst(["failed", "passed"]) == "passed"
    assert itqan_before.worst(["passed", "error"]) == "error"
    assert itqan_before.worst(["error", "timeout"]) == "timeout"


def test_a_test_file_given_twice_runs_once(project):
    assert itqan_before.test_files(project, ["tests/test_calc.py", "./tests/test_calc.py"]) == [
        "tests/test_calc.py"]


# ------------------------------------------------------------------ unreviewed, not checked, older proofs

def test_a_proof_with_no_review_says_unreviewed(project, capsys):
    (project / "calc.py").write_text(FIXED)
    itqan_proof.main(["run"])
    capsys.readouterr()
    itqan_proof.main(["show"])
    assert "UNREVIEWED" in capsys.readouterr().out
    assert "UNREVIEWED" in _words(_proof(project)) and "UNREVIEWED" in _words(_proof(project), "ar")
    assert "لم يراجع" in _words(_proof(project), "ar")
    itqan_proof.main(["run", "--review", "approve"])
    assert "UNREVIEWED" not in capsys.readouterr().out + _words(_proof(project))


def test_what_was_not_checked_is_shown(project, capsys):
    (project / "calc.py").write_text(FIXED)
    itqan_proof.main(["run", "--not-checked", "Windows paths", "--not-checked", "token ghp_" + "a" * 36])
    proof = _proof(project)
    assert len(proof["not_checked"]) == 2 and "ghp_" not in json.dumps(proof)
    assert "not checked (reported by Claude): Windows paths" in capsys.readouterr().out
    assert "Windows paths" in _words(proof) and "Windows paths" in _words(proof, "ar")


def test_proofs_saved_by_earlier_versions_still_display():
    old = {"schema": "nexika.itqan.proof/1", "project": "/p", "created": "2026-10-01T10:00:00",
           "commit": "abc1234",
           "checks": [{"name": "pytest", "passed": True, "seconds": 1, "command": "pytest -q"}],
           "review": {"verdict": "approve", "notes": []}, "requirements": []}
    text = itqan_proof.describe(old) + _words(old) + _words(old, "ar")
    assert "pytest" in text and "recorded failing" not in text and "UNREVIEWED" not in text


@pytest.mark.parametrize("odd", ["x", 3, ["a"], {"before": 1, "after": "x", "tests": 4, "changed": 2}])
def test_mizan_survives_odd_new_fields(odd):
    proof = {"checks": [], "created": "x", "before_after": odd, "not_checked": odd}
    for lang in ("en", "ar"):
        _words(proof, lang)
