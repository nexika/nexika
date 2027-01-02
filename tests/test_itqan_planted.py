"""itqan: plant small bugs in a copy and count how many the project's tests catch (#483)."""
from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import time

import pytest
from conftest import PLUGINS, _git

for folder in (PLUGINS / "itqan" / "scripts", PLUGINS / "mizan"):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))

import itqan_planted  # noqa: E402
import itqan_proof  # noqa: E402
from mizan import render  # noqa: E402

CODE = "def fee(total):\n    if total >= 100:\n        return 0\n    return 5\n"
WEAK = "from shop import fee\n\n\ndef test_fee():\n    assert fee(200) == 0\n    assert fee(10) == 5\n"
STRONG = WEAK + "    assert fee(100) == 0\n"
BOUNDARY = {"file": "shop.py", "old": "total >= 100", "new": "total > 100"}
FREE = {"file": "shop.py", "old": "return 5", "new": "return 0"}


def _start(root, files):
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text)
    _git(root, "init", "-q", "-b", "main")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "start")
    _git(root, "switch", "-q", "-c", "feat/fee")


@pytest.fixture
def project(tmp_path, monkeypatch):
    root = tmp_path / "proj"
    _start(root, {
        "pyproject.toml": "[project]\nname = 'shop'\n[tool.pytest.ini_options]\npythonpath = ['.']\n",
        "tests/test_shop.py": WEAK, "other.py": "X = 1\n", "shop.py": "def fee(total):\n    return 5\n"})
    (root / "shop.py").write_text(CODE)
    monkeypatch.setenv("ITQAN_HOME", str(tmp_path / "itqan"))
    monkeypatch.chdir(root)
    monkeypatch.setattr(itqan_proof, "_python_tool", lambda _root, tool: [sys.executable, "-m", tool])
    return root


def _plant(root, edits, *more):
    path = root.parent / "edits.json"
    path.write_text(edits if isinstance(edits, str) else json.dumps(edits))
    code = itqan_planted.main([str(path), *more])
    saved = itqan_proof.proof_dir(root) / "planted.json"
    return code, json.loads(saved.read_text()) if saved.exists() else None


def _tree(root):
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*")
            if p.is_file() and ".git" not in p.parts}


def _results(saved):
    return [edit["result"] for edit in saved["edits"]]


def test_a_weak_test_leaves_a_survivor_and_a_fixed_test_catches_it(project, capsys):
    before = _tree(project)
    code, saved = _plant(project, [BOUNDARY, FREE])
    assert code == 0 and _results(saved) == ["survived", "caught"]
    out = capsys.readouterr().out
    assert "1 of 2 planted bugs caught" in out and "total >= 100" in out and "total > 100" in out
    assert "not comparable between projects" in out and "not a sandbox" in out
    assert _tree(project) == before
    (project / "tests" / "test_shop.py").write_text(STRONG)
    assert _results(_plant(project, [BOUNDARY, FREE])[1]) == ["caught", "caught"]


@pytest.mark.skipif(not shutil.which("npm") or not shutil.which("node"), reason="needs node and npm")
def test_it_works_on_a_node_project(tmp_path, monkeypatch):
    root = tmp_path / "node"
    test = ("const test = require('node:test');\nconst assert = require('node:assert');\n"
            "const { fee } = require('../fee.js');\ntest('fee', () => { CHECKS });\n")
    weak = test.replace("CHECKS", "assert.equal(fee(200), 0); assert.equal(fee(10), 5);")
    _start(root, {"package.json": '{"name": "shop", "scripts": {"test": "node --test"}}',
                  "test/fee.test.js": weak, "fee.js": "exports.fee = () => 5;\n"})
    (root / "fee.js").write_text("exports.fee = (total) => (total >= 100 ? 0 : 5);\n")
    monkeypatch.setenv("ITQAN_HOME", str(tmp_path / "itqan"))
    monkeypatch.chdir(root)
    edits = [{"file": "fee.js", "old": ">= 100", "new": "> 100"},
             {"file": "fee.js", "old": "0 : 5", "new": "0 : 0"}]
    assert _results(_plant(root, edits)[1]) == ["survived", "caught"]
    strong = test.replace("CHECKS", "assert.equal(fee(100), 0); assert.equal(fee(10), 5);")
    (root / "test" / "fee.test.js").write_text(strong)
    assert _results(_plant(root, edits)[1]) == ["caught", "caught"]


@pytest.mark.parametrize("edit, why", [
    ({"file": "other.py", "old": "X = 1", "new": "X = 2"}, "not changed"),
    ({"file": "../edits.json", "old": "a", "new": "b"}, "not changed"),
    ({"file": "tests/test_shop.py", "old": "== 0", "new": "== 1"}, "test"),
    ({"file": "shop.py", "old": "not there", "new": "x"}, "0 times"),
    ({"file": "shop.py", "old": "total", "new": "x"}, "times"),
    ({"file": "shop.py", "old": "return 5", "new": "return 5"}, "changes nothing"),
    ({"file": "shop.py", "old": "return 5", "new": "return ("}, "before any assertion"),
    ({"file": "shop.py"}, "needs"),
    ("x", "needs"),
])
def test_an_edit_that_cannot_count_is_invalid_and_says_why(project, edit, why):
    (project / "tests" / "test_shop.py").write_text(STRONG)
    saved = _plant(project, [edit, FREE])[1]
    assert _results(saved) == ["invalid", "caught"]
    assert why in saved["edits"][0]["reason"]


def test_it_stops_when_the_tests_fail_before_any_edit(project, capsys):
    (project / "tests" / "test_shop.py").write_text(WEAK.replace("== 5", "== 6"))
    assert _plant(project, [FREE]) == (2, None)
    assert "fail before any bug is planted" in capsys.readouterr().err


def test_it_stops_when_the_tests_do_not_load_the_copy(project, capsys):
    (project / "tests" / "test_shop.py").write_text("def test_nothing():\n    assert True\n")
    assert _plant(project, [FREE]) == (2, None)
    assert "do not load" in capsys.readouterr().err


def test_a_timeout_is_its_own_result(project):
    loop = {"file": "shop.py", "old": "    return 5", "new": "    while True: pass"}
    saved = _plant(project, [loop, FREE], "--timeout", "4")[1]
    assert _results(saved) == ["timeout", "caught"]


def test_edits_past_the_cap_or_the_time_are_not_run(project):
    saved = _plant(project, [FREE, FREE, BOUNDARY], "--max", "1")[1]
    assert _results(saved) == ["caught", "not run", "not run"]
    saved = _plant(project, [FREE, BOUNDARY], "--minutes", "0")[1]
    assert _results(saved) == ["not run", "not run"]


@pytest.mark.parametrize("bad", ["{", "{}", "[]"])
def test_a_bad_edits_file_is_refused(project, bad, capsys):
    assert _plant(project, bad)[0] == 2
    assert "edits" in capsys.readouterr().err


def test_only_the_given_test_files_run(project):
    (project / "tests" / "test_slow.py").write_text("def test_broken():\n    assert False\n")
    assert _plant(project, [FREE])[0] == 2
    assert _results(_plant(project, [FREE], "--tests", "tests/test_shop.py")[1]) == ["caught"]


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX signals")
@pytest.mark.parametrize("signum", [signal.SIGINT, signal.SIGTERM])
def test_an_interrupt_leaves_the_working_tree_and_no_copy(project, tmp_path, signum):
    (project / "shop.py").write_text(CODE.replace("return 5", "import time\n    time.sleep(30)"))
    edits, temp = tmp_path / "edits.json", tmp_path / "temp"
    temp.mkdir()
    edits.write_text(json.dumps([BOUNDARY]))
    before = _tree(project)
    code = ("import sys; sys.path.insert(0, sys.argv.pop(1)); import itqan_proof, itqan_planted; "
            "itqan_proof._python_tool = lambda _r, tool: [sys.executable, '-m', tool]; "
            "sys.exit(itqan_planted.main(sys.argv[1:]))")
    run = subprocess.Popen([sys.executable, "-c", code, str(PLUGINS / "itqan" / "scripts"), str(edits)],
                           cwd=project, env={**os.environ, "TMPDIR": str(temp)}, stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL)
    deadline = time.monotonic() + 20
    while not list(temp.glob("itqan-planted-*/shop.py")) and time.monotonic() < deadline:
        time.sleep(0.05)
    run.send_signal(signum)
    assert run.wait(timeout=20) != 0
    assert not list(temp.glob("itqan-planted-*")) and _tree(project) == before


def test_the_proof_shows_the_result_and_says_when_the_code_changed_since(project, capsys):
    _plant(project, [BOUNDARY, FREE])
    itqan_proof.main(["run"])
    proof = json.loads((itqan_proof.proof_dir(project) / "latest.json").read_text())
    planted = proof["planted"]
    assert planted["caught"] == 1 and planted["total"] == 2 and not planted["stale"]
    assert proof["summary"]["checks_passed"] is True  # a survivor is for a person to read, not a failure
    assert "planted bugs: 1 of 2 caught" in capsys.readouterr().out
    for lang in ("en", "ar"):
        words = render.sections_text(render.proof_view(proof, lang))
        assert "total > 100" in words and "1" in words
    (project / "shop.py").write_text(CODE + "\n\nY = 1\n")
    itqan_proof.main(["run"])
    proof = json.loads((itqan_proof.proof_dir(project) / "latest.json").read_text())
    assert proof["planted"]["stale"] and "code or tests changed since" in capsys.readouterr().out


def test_a_proof_without_planted_bugs_says_nothing_about_them(project, capsys):
    itqan_proof.main(["run"])
    assert "planted bugs" not in capsys.readouterr().out


@pytest.mark.parametrize("odd", [
    "x", 3, ["a"], {"total": "x", "survived": 4}, {"survived": [1, {"file": 2}]}])
def test_mizan_survives_an_odd_planted_field(odd):
    render.sections_text(render.proof_view({"checks": [], "created": "x", "planted": odd}, "en"))
