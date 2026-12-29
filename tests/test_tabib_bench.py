"""The tabib benchmark (#347): kind accuracy and failure accuracy on real failed CI runs may never drop
below the baseline, case by case. benchmarks/tabib/bench.py prints the full report."""
from __future__ import annotations

import importlib.util
import json

import pytest
from conftest import PLUGINS

BENCH_DIR = PLUGINS.parent / "benchmarks" / "tabib"
spec = importlib.util.spec_from_file_location("tabib_bench", BENCH_DIR / "bench.py")
bench = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bench)
_spec = importlib.util.spec_from_file_location("nexika_secrets", PLUGINS.parent / "common" / "secrets.py")
common_secrets = importlib.util.module_from_spec(_spec)   # the shared one, not the standard library's
_spec.loader.exec_module(common_secrets)


@pytest.fixture(scope="module")
def report():
    return bench.run()


def test_no_case_the_baseline_got_right_is_now_wrong(report):
    baseline = json.loads(bench.BASELINE.read_text())
    lost = bench.regressions(report, baseline)
    assert not lost, "tabib got these right before and gets them wrong now:\n" + "\n".join(lost)


def test_a_lost_case_and_a_lower_accuracy_are_reported_and_a_new_case_is_not(report):
    every = [r["id"] for r in report["rows"]]
    wrong_kind = next(r for r in report["rows"] if not r["kind_right"])
    lost = bench.regressions(report, {"kind_right": every, "failures_right": every,
                                      "kind_accuracy": 1.0, "failure_accuracy": 1.0})
    assert any(line.startswith(f"kind: {wrong_kind['source']} ") for line in lost)
    assert any(line.startswith("kind_accuracy dropped") for line in lost)
    assert bench.regressions(report, {}) == []


def test_the_report_has_what_the_issue_asks_for(report):
    assert report["cases"] >= 150
    assert 0 < report["kind"]["accuracy"] <= 1 and 0 < report["failures"]["accuracy"] <= 1
    assert set(report["kind"]["confusion"]) <= set(bench.KINDS)
    assert {"trial", "held-out", "unseen"} == set(report["sets"])
    assert report["cause"]["total"] >= 10
    assert report["tokens"] == {"triage": 0, "diagnostician": "not measured offline"}
    assert report["ms"]["median"] > 0
    for field in ("test", "file", "line"):
        assert report["failures"]["fields"][field]["total"] > 0


def test_every_case_is_labelled_and_its_log_is_stored_small_and_redacted():
    cases = bench.load_cases()
    assert len({c["id"] for c in cases}) == len(cases)
    total = 0
    for case in cases:
        assert case["label"].strip(), case["source"]
        assert isinstance(case["expected"]["failures"], list), case["source"]
        if not case["jobs"]:
            assert case["log"] is None, case["source"]   # a run with no jobs has no log
            continue
        path = BENCH_DIR / case["log"]
        text = path.read_text(encoding="utf-8")
        assert len(text) <= 200_000, f"{case['log']} is {len(text)} bytes"
        assert not common_secrets.has_secret(text), case["log"]
        total += len(text)
    assert total <= 5_000_000   # raised from 3.5 MB for #465's set, the maintainer's choice


def test_cases_need_a_known_kind(tmp_path, monkeypatch):
    (tmp_path / "x.json").write_text(json.dumps({"project": "a/b", "runs": [
        {"id": 1, "jobs": [], "log": None, "expected": {"kind": ["config"], "failures": []}}]}))
    monkeypatch.setattr(bench, "CASES", tmp_path)
    with pytest.raises(ValueError, match="expected kind must be one of"):
        bench.load_cases()


def test_the_diagnosis_runs_offline_and_puts_tabib_back(monkeypatch):
    """No GitHub call, no git, no model: forge's own command runner is never reached."""
    def refuse(*args, **kwargs):
        raise AssertionError(f"a command ran: {args}")

    monkeypatch.setattr(bench.forge, "run_tool", refuse)
    before = bench.forge.failed_log, bench.compare.own_modules
    case = next(c for c in bench.load_cases()
                if c["set"] == "trial" and c["expected"]["failures"] and c["log"])
    record, took = bench.diagnose(case)
    assert record["failures"] and took > 0
    assert (bench.forge.failed_log, bench.compare.own_modules) == before


def test_a_failure_matches_by_test_file_line_and_message():
    found = {"failures": [{"test": "tests/test_x.py::test_y", "file": "tests/test_x.py", "line": 12,
                           "message": "AssertionError: 1 != 2"}]}
    assert bench.score_failures(found, [{"test": "test_y", "file": "tests/test_x.py", "line": 12}])["right"]
    assert bench.score_failures(found, [{"message": "assertionerror"}])["right"]
    missed = bench.score_failures(found, [{"file": "tests/test_x.py", "line": 13}])
    assert not missed["right"] and missed["fields"]["file"] == [1, 1] and missed["fields"]["line"] == [0, 1]
    assert not bench.score_failures({"failures": []}, [{"file": "a.py"}])["right"]


def test_the_costly_mistakes_are_named():
    assert bench.costly("code", "flaky") == "flaky for a real bug"
    assert bench.costly("infra", "code") == "code for infrastructure"
    assert bench.costly("setup", "code") == ""


def test_markdown_shows_the_baseline_and_the_confusion_table(report):
    text = bench.markdown(report, {"kind_accuracy": 0.5})
    assert "| Kind right |" in text and "(baseline 50.0%)" in text
    assert "## Kinds: expected (rows) and what tabib said (columns)" in text
    assert "## Costly mistakes" in text and "| **all held-out** |" in text


def test_a_temporary_folder_behind_a_link_changes_nothing(tmp_path, monkeypatch):
    """macOS's temporary folder is reached through a link (/var -> /private/var)."""
    real = tmp_path / "real"
    real.mkdir()
    (tmp_path / "link").symlink_to(real)
    monkeypatch.setenv("TMPDIR", str(tmp_path / "link"))
    monkeypatch.setattr(bench.tempfile, "tempdir", None)
    case = next(c for c in bench.load_cases() if c["log"])
    record, _ = bench.diagnose(case)
    assert record["kind"] in bench.KINDS


def _triage(source: str) -> dict:
    case = next(c for c in bench.load_cases() if c["source"] == source)
    return bench.diagnose(case)[0]


def test_npm_10_no_matching_version_is_a_dependency_failure():
    """express 35053857520 (#361): npm 10 prints 'npm error', not 'npm ERR!'."""
    record = _triage("express.json:35053857520")
    assert record["kind"] == "dependency"
    assert any("No matching version found for proxy-addr@^2.0.8" in e for e in record["evidence"])
    assert "npm error code ETARGET" in record["errors"]


def test_a_package_mirror_that_will_not_download_is_infra():
    """black 31070601941 (#361): yum could not download the epel mirror's metadata."""
    record = _triage("black.json:31070601941")
    assert (record["kind"], record["detail"]) == ("infra", {"signal": "download"})
    assert any("Failed to download metadata for repo 'epel'" in e for e in record["evidence"])


def test_a_setup_action_answered_with_an_html_page_is_infra():
    """fastify 30849839665 (#361): setup-nsolid's download site answered 403 with an HTML page."""
    record = _triage("fastify.json:30849839665")
    assert (record["kind"], record["detail"]) == ("infra", {"signal": "download"})
    assert any("<html>" in e for e in record["evidence"])


def test_a_link_checker_refused_by_a_known_site_is_setup():
    """fastify 32202758629 (#361): medium.com answers link checkers with 403; the fix allowed 403."""
    record = _triage("fastify.json:32202758629")
    assert record["kind"] == "setup"
    assert any("[403] https://medium.com/" in e for e in record["evidence"])


@pytest.mark.parametrize("run", ["30838060511", "30243111728", "30243111708", "30243109738"])
def test_an_input_the_action_does_not_know_is_quoted_for_setup(run):
    """black (#361): actions/setup-python 7.0.0 dropped the pip-install input, so nothing was installed."""
    record = _triage(f"black.json:{run}")
    assert record["kind"] == "setup"
    assert any("Unexpected input(s) 'pip-install'" in e for e in record["evidence"])


def test_the_json_report_is_enough_to_write_the_summary_again(report):
    """#394: `--json` keeps every case's result; the summary and the check come back the same from it."""
    kept = json.loads(json.dumps(report))
    assert bench.summarise(kept["rows"]) == kept
    baseline = json.loads(bench.BASELINE.read_text())
    assert bench.markdown(kept, baseline) == bench.markdown(report, baseline)
    assert bench.regressions(kept, baseline) == bench.regressions(report, baseline)


def test_a_case_whose_log_is_missing_or_not_utf8_is_flagged_and_the_rest_is_scored(tmp_path, monkeypatch):
    """#394: one damaged case must not stop the report; it counts as wrong and is named."""
    project = json.loads((bench.CASES / "click.json").read_text())
    first, second = [r for r in project["runs"] if r.get("log")][:2]
    latin = tmp_path / "latin.log"
    latin.write_bytes((bench.HERE / second["log"]).read_bytes() + b"\ncaf\xe9\n")
    first = {**first, "log": str(tmp_path / "gone.log")}
    second = {**second, "log": str(latin)}
    cases = tmp_path / "cases"
    cases.mkdir()
    (cases / "click.json").write_text(json.dumps({**project, "runs": [first, second]}))
    monkeypatch.setattr(bench, "CASES", cases)
    result = bench.run()
    rows = {r["id"]: r for r in result["rows"]}
    assert not rows[int(first["id"])]["kind_right"] and "gone.log" in rows[int(first["id"])]["error"]
    assert rows[int(second["id"])]["kind_right"] and not rows[int(second["id"])].get("error")
    text = bench.markdown(result)
    assert "## Cases that could not be read" in text and "gone.log" in text


def test_the_unseen_set_has_runs_from_projects_tabib_was_never_fixed_against():
    cases = bench.load_cases()
    unseen = [c for c in cases if c["set"] == "unseen"]
    before = {c["project"] for c in cases if c["set"] != "unseen"}
    # #465 asked for 50; AutoMapper's 8 runs were left out for its license before tabib ran on them
    assert len(unseen) >= 49
    assert not before & {c["project"] for c in unseen}
    assert {c.get("provider", "github") for c in unseen} == {"github", "gitlab"}


def test_a_gitlab_case_is_replayed_as_a_pipeline_with_its_stage_as_the_step():
    case = {"id": 7, "project": "group/proj", "provider": "gitlab", "branch": "main",
            "jobs": [{"name": "test", "conclusion": "failure", "stage": "check"},
                     {"name": "lint", "conclusion": "success", "stage": "check"}]}
    run = bench.as_run(case)
    assert run["provider"] == "gitlab" and run["url"] == "https://gitlab.com/group/proj/-/pipelines/7"
    assert [j["failed_step"] for j in run["jobs"]] == ["check", ""]
    with bench.offline(case, "test\tcheck\tboom") as info:
        assert info["host"] == "gitlab"


def _collect():
    spec = importlib.util.spec_from_file_location("tabib_collect", BENCH_DIR / "collect.py")
    collect = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(collect)
    return collect


def test_collect_keeps_each_job_s_edges_and_the_lines_near_an_error():
    collect = _collect()
    log = "\n".join([f"a\tstep\tline {i}" for i in range(100)] + ["a\tstep\tERROR: it broke"]
                    + [f"a\tstep\tafter {i}" for i in range(100)])
    kept = collect.cut(log, 3).splitlines()
    assert "a\tstep\tline 0" in kept and "a\tstep\tERROR: it broke" in kept and "a\tstep\tafter 99" in kept
    assert "a\tstep\tline 50" not in kept and len(kept) < 80


def test_collect_shrinks_a_noisy_log_until_it_is_small_and_keeps_tabib_s_triage():
    # every line looks important, so no cut alone gets under the limit (fdroidserver's negative tests)
    collect = _collect()
    key = "a\tstep\tFAILED tests/x.py::test_it - AssertionError"
    noise = [f"a\tstep\tERROR: expected error number {i} from a negative test" for i in range(8000)]
    whole = "\n".join(noise[:4000] + [key] + noise[4000:])

    class FakeBench:
        @staticmethod
        def diagnose(case, log):
            failed = "FAILED tests/x.py::test_it" in log
            return {"kind": "code" if failed else "unknown", "failures": ["test_it"] if failed else []}, 0.0

    text = collect.excerpt(FakeBench, {"id": 1}, whole)
    assert len(text) <= collect.MAX_EXCERPT
    assert key in text
    assert collect.triage_of(FakeBench, {"id": 1}, text) == collect.triage_of(FakeBench, {"id": 1}, whole)


def test_collect_never_drops_a_unittest_header_or_a_traceback_frame():
    # A GitLab trace puts the time and the stream between the step and "ERROR: test_x" (#463), and a
    # frame's line is what a label names: shrinking must keep both, whatever tabib reads today.
    collect = _collect()
    names = collect.NAMES_FAILURE
    assert names.search("tests:unit\ttest\t2026-12-02T21:57:19.699Z 01E ERROR: test_empty (a.B)")
    assert names.search('job\tstep\t  File "/builds/g/p/tests/test_a.py", line 38, in test_empty')
    assert not collect.NAMES_FAILURE.search("a\tstep\tERROR: expected error number 3 from a negative test")


def test_collect_a_renamed_repo_s_own_runs_are_not_from_a_fork():
    # square/okhttp became lysine-dev/okhttp: its pushes to main named the new full name (#465)
    collect = _collect()
    repo = {"full_name": "lysine-dev/okhttp"}
    own = {"head_repository": {"full_name": "lysine-dev/okhttp"}, "repository": repo}
    fork = {"head_repository": {"full_name": "someone/okhttp"}, "repository": repo}
    assert collect.from_fork(own) is False
    assert collect.from_fork(fork) is True
    assert collect.from_fork({"head_repository": None, "repository": {"full_name": "a/b"}}) is False


def test_collect_keeps_one_copy_of_a_failure_line_that_every_matrix_job_repeats():
    # sinatra: 11 matrix jobs print the same failing test, so protecting every copy kept logs huge (#465)
    collect = _collect()
    key = "\tstep\t2026-12-01T10:00:00.0000000Z test/compile_test.rb:24: Mustermann::CompileError expected"
    noise = "\tstep\t2026-12-01T10:00:00.0000000Z noise line "
    jobs = [[f"job {j}{noise}{i} " + "x" * 80 for i in range(40)] + [f"job {j}{key}"] for j in range(60)]
    whole = "\n".join(line for job in jobs for line in job)

    class FakeBench:
        @staticmethod
        def diagnose(case, log):
            return {"kind": "code" if "compile_test.rb:24" in log else "unknown"}, 0.0

    text = collect.excerpt(FakeBench, {"id": 1}, whole)
    assert len(text) <= collect.MAX_EXCERPT
    assert "compile_test.rb:24: Mustermann::CompileError expected" in text


def test_collect_a_compiler_warning_or_include_chain_does_not_name_a_failure():
    # graphviz and gnutls build logs hold ~900 of them; protecting them kept the logs over 200 KB (#465)
    collect = _collect()
    assert not collect.names_failure("b\tbuild\tinfo.c:36:13: warning: comparing floating-point [-Wfloat]")
    assert not collect.names_failure("b\tbuild\tIn file included from ../../lib/x509/x509_ext.c:30:")
    assert not collect.names_failure("b\tbuild\t                 from priority.c:27:")
    assert collect.names_failure("b\tbuild\tcore.h:761:3: error: useless cast [-Werror=useless-cast]")
    assert collect.names_failure("b\tbuild\tsrc/app.py:12: in test_x")
    assert collect.names_failure("b\tbuild\tFAILED tests/test_x.py::test_y - assert 1 == 2")
