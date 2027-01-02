"""The "CI passed" gate: green only when every job ran and passed (#485)."""
from __future__ import annotations

import importlib.util

import pytest
from conftest import REPO

WORKFLOW = (REPO / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
ENGINE = "lawha engine (build + browser tests)"


@pytest.fixture(scope="module")
def gate():
    spec = importlib.util.spec_from_file_location("ci_gate", REPO / ".github" / "ci_gate.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _job(name, conclusion="success", status="completed"):
    return {"name": name, "status": status, "conclusion": conclusion}


def _push_run(**changed):
    """Run 52557535205 (a push to main) as the jobs API gave it; `changed` replaces one job by key."""
    jobs = {
        "lint": _job("lint"),
        "linux": _job("test (py3.10, ubuntu-latest)"),
        "macos": _job("test (py3.13, macos-latest)"),
        "validate": _job("claude plugin validate"),
        "engine": _job(ENGINE),
        "changes": _job("detect lawha engine changes", "skipped"),
        "notes": _job("change notes", "skipped"),
        "gate": _job("CI passed", None, "in_progress"),
    }
    jobs.update(changed)
    return [job for job in jobs.values() if job]


def test_a_run_where_every_job_passed_is_green(gate):
    assert gate.problems(_push_run()) == []


def test_a_job_that_never_got_a_runner_fails_the_gate(gate):
    jobs = _push_run(macos=_job("test (py3.13, macos-latest)", "cancelled"))
    assert gate.problems(jobs) == ["test (py3.13, macos-latest): cancelled"]


@pytest.mark.parametrize("conclusion", ["failure", "timed_out", "startup_failure", "stale", "neutral", None])
def test_only_success_passes(gate, conclusion):
    assert gate.problems(_push_run(lint=_job("lint", conclusion))) == [f"lint: {conclusion}"]


def test_the_engine_may_be_skipped_but_the_tests_may_not(gate):
    assert gate.problems(_push_run(engine=_job(ENGINE, "skipped"))) == []
    skipped = _push_run(macos=_job("test (py3.13, macos-latest)", "skipped"))
    assert gate.problems(skipped) == ["test (py3.13, macos-latest): skipped"]


def test_an_optional_job_that_ran_and_failed_fails_the_gate(gate):
    assert gate.problems(_push_run(notes=_job("change notes", "failure"))) == ["change notes: failure"]


def test_no_jobs_at_all_fails_the_gate(gate):
    assert gate.problems([]) and gate.problems([_job("CI passed", None, "in_progress")])


def test_it_waits_for_the_api_to_catch_up(gate):
    late = _push_run(macos=_job("test (py3.13, macos-latest)", None, "in_progress"))
    answers = [late, _push_run()]
    waits = []
    assert gate.settled(lambda: answers.pop(0), waits.append) == _push_run()
    assert len(waits) == 1


def test_it_stops_waiting_and_fails_when_a_job_never_finishes(gate):
    late = _push_run(macos=_job("test (py3.13, macos-latest)", None, "in_progress"))
    assert gate.problems(gate.settled(lambda: late, lambda _s: None)) == [
        "test (py3.13, macos-latest): in_progress"]


def test_the_names_the_gate_knows_are_in_the_workflow(gate):
    for name in (gate.SELF, *gate.MAY_SKIP):
        assert f"name: {name}\n" in WORKFLOW


def test_the_workflow_runs_the_gate_and_lets_it_read_the_jobs():
    job = WORKFLOW[WORKFLOW.index("\n  ci-ok:"):]
    assert "python3 .github/ci_gate.py" in job
    assert "actions: read" in job and "contents: read" in job
    assert "needs.*.result" not in job


def test_the_gate_waits_for_every_other_job():
    names = [line[2:-1] for line in WORKFLOW[WORKFLOW.index("\njobs:"):].splitlines()
             if line.startswith("  ") and line[2] not in " #" and line.endswith(":")]
    needs = WORKFLOW[WORKFLOW.index("\n  ci-ok:"):].split("needs: [", 1)[1].split("]", 1)[0].split(", ")
    assert sorted(needs) == sorted(set(names) - {"ci-ok"})
