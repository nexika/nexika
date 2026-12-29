"""The amin benchmark (#467): on this repo's own releases, every version must be the one amin's rule gives
for the notes it consumed, and every merged PR that changed a plugin must reach a release with a change
note. benchmarks/amin/bench.py prints the full report."""
from __future__ import annotations

import importlib.util
import json

import pytest
from conftest import PLUGINS

BENCH_DIR = PLUGINS.parent / "benchmarks" / "amin"
spec = importlib.util.spec_from_file_location("amin_bench", BENCH_DIR / "bench.py")
bench = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bench)

NO_TRIAGE = {"triage_runs_found": 0, "proposals_found": 0, "session_transcripts_searched": 3,
             "amin_log_folder_exists": False, "issues_in_repo": 5}


@pytest.fixture(scope="module")
def report():
    return bench.run()


@pytest.fixture
def suite(tmp_path):
    """A marketplace of two plugins, a and b, released as a whole as "suite"."""
    (tmp_path / ".claude-plugin").mkdir()
    (tmp_path / ".claude-plugin" / "marketplace.json").write_text('{"name": "suite"}')
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "suite"\nversion = "0.1.0"\n')
    for name in ("a", "b"):
        (tmp_path / "plugins" / name / ".claude-plugin").mkdir(parents=True)
        (tmp_path / "plugins" / name / ".claude-plugin" / "plugin.json").write_text(
            json.dumps({"name": name, "version": "0.1.0"}))
    return tmp_path


def commit(order, files, pr=None, labels=()):
    return {"order": order, "sha": f"c{order}", "date": "2026-10-01T00:00:00Z", "subject": f"change {order}",
            "pr": pr, "labels": list(labels), "files": [list(f) for f in files]}


def release(order, project, version, section="- something (#1)", version_in_file=None):
    return {"tag": f"{project}-v{version}", "project": project, "version": version, "sha": f"c{order}",
            "version_in_file": version_in_file or version, "changelog_section": section,
            "github_release": {"published": "2026-10-01", "prerelease": False, "draft": False}}


def history(commits, releases):
    return {"repo": "x/y", "collected": "2026-12-29", "head": commits[-1]["sha"], "commits": commits,
            "releases": releases, "merged_prs_not_on_main": []}


def first_release_of_a():
    """a 0.1.0 released at commit 1 from one note added in PR 10."""
    return ([commit(0, [("A", "plugins/a/x.py"), ("A", "changelog.d/a/10.added.md")], pr=10),
             commit(1, [("D", "changelog.d/a/10.added.md"), ("A", "plugins/a/CHANGELOG.md")], pr=11)],
            [release(1, "a", "0.1.0")])


def test_a_version_that_does_not_follow_the_notes_is_wrong(suite):
    commits, releases = first_release_of_a()
    commits += [commit(2, [("M", "plugins/a/x.py"), ("A", "changelog.d/a/12.fixed.md")], pr=12),
                commit(3, [("D", "changelog.d/a/12.fixed.md"), ("M", "plugins/a/CHANGELOG.md"),
                           ("M", "plugins/a/.claude-plugin/plugin.json")], pr=13)]
    releases.append(release(3, "a", "0.2.0", section="- fix (#12)"))   # fixes only: 0.1.1
    got = bench.score(history(commits, releases), NO_TRIAGE, suite)
    rel = got["releases"]
    assert rel["judged"] == 1 and rel["right"] == 0
    [wrong] = rel["wrong"]
    assert (wrong["tag"], wrong["previous"], wrong["expected"]) == ("a-v0.2.0", "0.1.0", "0.1.1")
    assert wrong["types"] == ["fixed"]
    assert [r["verdict"] for r in rel["rows"]] == ["first", "wrong"]
    assert got["pass_line"]["no_wrong_version"] is False


def test_the_umbrella_follows_every_note_released_with_it(suite):
    commits, releases = first_release_of_a()
    releases.append(release(1, "suite", "0.1.0"))
    commits += [commit(2, [("M", "plugins/a/y.py"), ("A", "changelog.d/a/12.changed.md")], pr=12),
                commit(3, [("D", "changelog.d/a/12.changed.md"), ("M", "plugins/a/CHANGELOG.md")], pr=13)]
    releases += [release(3, "a", "0.2.0", section="- c (#12)"), release(3, "suite", "0.1.1")]
    got = bench.score(history(commits, releases), NO_TRIAGE, suite)
    rows = {r["tag"]: r for r in got["releases"]["rows"]}
    assert rows["a-v0.2.0"]["verdict"] == "right"
    assert (rows["suite-v0.1.1"]["verdict"], rows["suite-v0.1.1"]["expected"]) == ("wrong", "0.2.0")


def test_a_pr_that_changes_a_plugin_without_a_note_or_the_label_is_missing_one(suite):
    commits, releases = first_release_of_a()
    commits += [commit(2, [("M", "plugins/a/x.py"), ("M", "plugins/b/y.py"),
                           ("A", "changelog.d/b/12.fixed.md")], pr=12),
                commit(3, [("M", "plugins/b/README.md")], pr=13, labels=["no-changelog"]),
                commit(4, [("M", "plugins/a/CHANGELOG.md"), ("M", "tests/test_a.py")], pr=14),
                commit(5, [("M", "plugins/a/x.py")])]   # pushed to main without a PR
    notes = bench.score(history(commits, releases), NO_TRIAGE, suite)["notes"]
    assert [(m["pr"], m["project"]) for m in notes["missing"]] == [(12, "a"), (None, "a")]
    assert [(m["pr"], m["project"], m["docs_only"]) for m in notes["labelled"]] == [(13, "b", True)]
    assert notes["with_note"] == 1 and notes["pairs"] == 4
    assert notes["direct_pushes"] == ["c5"]


def test_a_note_deleted_outside_a_release_is_lost_and_one_not_released_yet_is_pending(suite):
    commits, releases = first_release_of_a()
    commits += [commit(2, [("M", "plugins/a/x.py"), ("A", "changelog.d/a/12.fixed.md")], pr=12),
                commit(3, [("D", "changelog.d/a/12.fixed.md")], pr=13),
                commit(4, [("M", "plugins/b/y.py"), ("A", "changelog.d/b/14.fixed.md")], pr=14)]
    got = bench.score(history(commits, releases), NO_TRIAGE, suite)
    fate = got["notes"]["fate"]
    assert fate["released"] == 1
    assert [(n["path"], n["deleted_by"]) for n in fate["lost"]] == [("changelog.d/a/12.fixed.md", 13)]
    assert [n["path"] for n in fate["pending"]] == ["changelog.d/b/14.fixed.md"]
    assert got["pass_line"]["no_missing_note"] is False


def test_a_release_whose_files_disagree_with_its_tag_is_named(suite):
    commits, releases = first_release_of_a()
    releases[0] = release(1, "a", "0.1.0", section="- the note (#10)", version_in_file="0.0.9")
    releases[0]["github_release"] = None
    [row] = bench.score(history(commits, releases), NO_TRIAGE, suite)["releases"]["rows"]
    assert row["problems"] == ["version file says 0.0.9", "no GitHub Release"]
    releases[0] = release(1, "a", "0.1.0", section=None)
    [row] = bench.score(history(commits, releases), NO_TRIAGE, suite)["releases"]["rows"]
    assert row["problems"] == ["no CHANGELOG section for 0.1.0"]


def test_a_numbered_note_missing_from_the_changelog_section_is_named(suite):
    commits, releases = first_release_of_a()
    releases[0] = release(1, "a", "0.1.0", section="- an unrelated line (#9)")
    [row] = bench.score(history(commits, releases), NO_TRIAGE, suite)["releases"]["rows"]
    assert row["problems"] == ["CHANGELOG section lacks note #10"]


def test_triage_is_not_measured_without_proposals(suite):
    commits, releases = first_release_of_a()
    got = bench.score(history(commits, releases), NO_TRIAGE, suite)
    assert got["triage"]["measured"] is False
    assert got["pass_line"]["triage_labels_accepted"] is None


def test_a_lost_right_version_or_a_new_missing_note_is_a_regression(report):
    baseline = bench.to_baseline(report)
    assert bench.regressions(report, baseline) == []
    worse = json.loads(json.dumps(report))
    row = next(r for r in worse["releases"]["rows"] if r["verdict"] == "right")
    row["verdict"] = "wrong"
    worse["notes"]["missing"].append({"pr": 999, "project": "amin", "sha": "x"})
    lost = bench.regressions(worse, baseline)
    assert any(line.startswith(f"version: {row['tag']}") for line in lost)
    assert any(line.startswith("note: #999 amin") for line in lost)
    assert bench.regressions(report, {}) == []


def test_no_release_or_pr_the_baseline_got_right_is_now_wrong(report):
    baseline = json.loads(bench.BASELINE.read_text())
    lost = bench.regressions(report, baseline)
    assert not lost, "amin's rules now disagree with these releases:\n" + "\n".join(lost)


def test_the_report_counts_this_repo_s_releases(report):
    rel = report["releases"]
    assert rel["judged"] >= 10   # the draft pass line counts at least 10 releases
    assert rel["tags"] >= rel["judged"] + len(rel["first"])
    assert report["notes"]["pairs"] > 100
    assert report["triage"]["measured"] is False
    assert set(report["pass_line"]) == {"releases_judged", "no_wrong_version", "no_missing_note",
                                        "triage_labels_accepted"}


def test_the_markdown_has_the_pass_line_and_every_wrong_version(report):
    text = bench.markdown(report)
    assert "Pass line" in text and "Triage" in text
    for row in report["releases"]["wrong"]:
        assert row["tag"] in text


def test_the_stored_history_is_small_and_holds_no_secret():
    raw = (BENCH_DIR / "cases" / "history.json").read_text(encoding="utf-8")
    assert len(raw) < 1_000_000
    for marker in ("ghp_", "github_pat_", "sk-ant-", "BEGIN PRIVATE KEY"):
        assert marker not in raw
