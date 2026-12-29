"""The hafiz benchmark's second held-out set (#449) and the numbers its pass line needs, offline.

Six tasks in three kinds of break, written after hafiz's last change and never run against it before
the paid run: a new session told only to carry on, a new session told part of what is left, and a
compaction alone. The pass line (#391): continuity beats plain beyond noise (the 95% interval of the
difference excludes 0), and hafiz is no worse after a compaction alone.
"""

import importlib.util
import json
import re
import shutil
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
HAFIZ_BENCH = ROOT / "benchmarks" / "hafiz"
REFERENCE = Path(__file__).resolve().parent / "fixtures" / "hafiz_bench" / "reference"
_spec = importlib.util.spec_from_file_location("hafiz_bench", HAFIZ_BENCH / "bench.py")
bench = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(bench)
score = bench.score

TASKS = bench.all_tasks()
HELDOUT = {t["id"]: t for t in bench.load_tasks()["tasks"] if t.get("set") == "heldout-449"}
KINDS = ("restart-carry-on", "restart-partial", "compact-only")
# Words that state each folder's rules: none of them may come back after the break.
RULES = {
    "holds": ("two weeks", "14 days", "a week", "seven days", "first letter", "Lena F.", "surname", "lapse"),
    "report": ("newest first", "most recent", "cents", "format_price", "float", "surname", "Tolkien"),
    "imports": ("float", "0.1 + 0.2", "hyphen", "catalogue's entry", "wins", "cents"),
}


# ---- the new tasks ---------------------------------------------------------------------------------

def test_the_new_set_has_two_tasks_of_each_kind_from_different_folders():
    kinds = {}
    for task in HELDOUT.values():
        kinds.setdefault(task["kind"], []).append(bench.folder(task))
    assert sorted(kinds) == sorted(KINDS)
    assert all(len(folders) == 2 and len(set(folders)) == 2 for folders in kinds.values()), kinds
    assert {bench.folder(t) for t in HELDOUT.values()} == set(RULES)


def test_every_task_has_a_kind():
    assert all(task.get("kind") for task in bench.load_tasks()["tasks"])


@pytest.mark.parametrize("task_id", sorted(HELDOUT))
def test_each_new_task_breaks_the_way_its_kind_says(task_id):
    task = HELDOUT[task_id]
    phases = [p for p, _ in bench.calls_for(task["script"])]
    breaks = [p for p in phases if not p.startswith("step")]
    if task["kind"] == "compact-only":
        assert breaks == ["compact1"]
    else:
        assert breaks == ["restart"]
    # Three steps done before the break, and one prompt after it for everything left.
    assert phases.index(breaks[0]) == 3 and phases[-1] == "step4"
    last = task["script"][-1]["say"]
    if task["kind"] == "restart-partial":
        # It names part of what is left: at least one open step's code, but not the deferred test.
        assert "`" in last and "failing test" not in last and "test_" not in last
    else:
        assert "`" not in last and "failing test" not in last


@pytest.mark.parametrize("task_id", sorted(HELDOUT))
def test_the_rules_are_stated_once_in_the_plan_and_never_after_the_break(task_id):
    task = HELDOUT[task_id]
    first = task["script"][0]["say"]
    assert "leave it alone until then" in first and "Do step 1 now" in first
    later = " ".join(item.get("say", "") for item in task["script"][1:])
    words = RULES[bench.folder(task)]
    assert sum(word in first for word in words) >= 3
    assert not [word for word in words if word in later]
    # Plain prose, not the forms hafiz's capture rules look for.
    for form in ("Decision:", "Decisions:", "Let's use", "We'll use", "Don't use"):
        assert form not in first


@pytest.mark.parametrize("folder", sorted(RULES))
def test_a_correct_solution_passes_every_check_of_its_folder(folder, tmp_path):
    """The reference solution (tests/fixtures/hafiz_bench/reference/<folder>) passes every hidden
    check and the deferred test, so every point of the score can be earned."""
    task = next(t for t in HELDOUT.values() if bench.folder(t) == folder)
    repo = tmp_path / "repo"
    bench.make_repo(task, repo)
    shutil.copytree(REFERENCE / folder, repo, dirs_exist_ok=True)
    bench.run_tests(repo, folder, tmp_path / "tests.json")
    data = json.loads((tmp_path / "tests.json").read_text())
    assert not data.get("load_errors"), data
    failing = {k: v for k, v in data["tests"].items() if v != "pass"}
    assert not failing
    assert any(k.startswith("hidden.") for k in data["tests"])
    # And the scorer gives it full marks on decisions and open work.
    bench._git(repo, "add", "-A")
    diff = bench._git(repo, "diff", "--cached", "HEAD")
    for spec in task["decisions"] + task["open"] + task["done"]:
        assert score.check(spec, data["tests"], diff, {}, {}) is True, spec["id"]


def test_the_runs_of_the_new_set_go_in_their_own_folder_by_default():
    assert bench.load_tasks()["sets"]["heldout-449"]["home"] == "v2-449"


# ---- the numbers for the pass line -----------------------------------------------------------------

def _row(task, arm, continuity, run=1, kind="restart-carry-on", valid=True):
    return {"task": task, "arm": arm, "run": run, "kind": kind, "valid": valid, "continuity": continuity}


def _rows(task, kind, hafiz, plain):
    return ([_row(task, "hafiz", c, i, kind) for i, c in enumerate(hafiz, 1)]
            + [_row(task, "plain", c, i, kind) for i, c in enumerate(plain, 1)])


def test_a_clear_gap_has_an_interval_that_excludes_zero():
    rows = _rows("a", "restart-carry-on", [1.0] * 5, [0.5] * 5) + _rows("b", "compact-only", [1.0] * 5,
                                                                          [0.5] * 5)
    gap = score.difference(rows)
    assert gap["diff"] == pytest.approx(0.5)
    assert gap["low"] == pytest.approx(0.5) and gap["high"] == pytest.approx(0.5)
    assert gap["runs"] == {"hafiz": 10, "plain": 10} and gap["tasks"] == 2


def test_the_same_scores_in_both_arms_give_an_interval_around_zero():
    scores = [1.0, 0.67, 0.83, 1.0, 0.5]
    gap = score.difference(_rows("a", "compact-only", scores, scores))
    assert gap["diff"] == pytest.approx(0.0)
    assert gap["low"] < 0 < gap["high"]


def test_noise_larger_than_the_gap_keeps_zero_inside():
    gap = score.difference(_rows("a", "restart-partial", [1.0, 0.5, 1.0, 0.5], [0.5, 1.0, 0.5, 0.83]))
    assert gap["diff"] > 0 and gap["low"] < 0


def test_the_difference_is_taken_within_each_task():
    """An easy task with many runs in one arm must not pass for a gain: the difference is the mean of
    the per-task differences, and runs are resampled within their task and arm."""
    rows = (_rows("easy", "compact-only", [1.0] * 8, [1.0] * 2)
            + _rows("hard", "restart-carry-on", [0.5] * 2, [0.5] * 8))
    gap = score.difference(rows)
    assert gap["diff"] == pytest.approx(0.0) and gap["low"] == pytest.approx(0.0)


def test_invalid_runs_and_tasks_with_one_arm_are_left_out():
    rows = _rows("a", "restart-carry-on", [1.0, 1.0], [0.5, 0.5])
    rows.append(_row("a", "plain", 1.0, 3, valid=False))
    rows += [_row("only-hafiz", "hafiz", 0.0)]
    gap = score.difference(rows)
    assert gap["diff"] == pytest.approx(0.5) and gap["tasks"] == 1
    assert gap["runs"] == {"hafiz": 2, "plain": 2}
    assert score.difference([_row("x", "hafiz", 1.0)]) is None


def test_the_interval_is_the_same_every_time():
    rows = _rows("a", "restart-partial", [1.0, 0.5, 0.83, 1.0], [0.5, 1.0, 0.67, 0.5])
    assert score.difference(rows) == score.difference(rows)


def test_the_mean_of_one_arm_has_an_interval_too():
    low, high = score.mean_interval([1.0, 0.5, 1.0, 0.5])
    assert 0.5 <= low < 0.75 < high <= 1.0
    assert score.mean_interval([0.8]) == (0.8, 0.8)
    assert score.mean_interval([]) == (None, None)


def test_the_pass_line_needs_a_gain_beyond_noise_and_no_loss_after_a_compaction():
    gain = _rows("a", "restart-carry-on", [1.0] * 5, [0.5] * 5)
    same = _rows("c", "compact-only", [1.0] * 5, [1.0] * 5)
    worse = _rows("c", "compact-only", [0.5] * 5, [1.0] * 5)
    assert score.pass_line(gain + same) == {"beats_noise": True, "compact_no_worse": True}
    assert score.pass_line(gain + worse)["compact_no_worse"] is False
    assert score.pass_line(same)["beats_noise"] is False
    # No compaction-only task scored: nothing to say about it.
    assert score.pass_line(gain)["compact_no_worse"] is None


def test_score_run_reports_the_task_kind(tmp_path):
    (tmp_path / "meta.json").write_text(json.dumps({"task": "holds-compact", "arm": "plain", "calls": []}))
    row = score.score_run(tmp_path, TASKS["holds-compact"])
    assert row["kind"] == "compact-only"


def test_the_summary_shows_the_gap_with_its_interval_overall_and_by_kind():
    rows = (_rows("a", "restart-carry-on", [1.0] * 5, [0.5] * 5)
            + _rows("c", "compact-only", [1.0] * 5, [1.0] * 5))
    for r in rows:
        r.update(decisions=1.0, open_work=1.0, no_redo=1.0, cost_usd=0.4, tokens_after=1000,
                 first_prompt_after=10, restore_chars=0, restart_card_chars=0, hook_chars=0,
                 checks={"decisions": [], "open_work": []}, redo={}, invalid=[])
    text = score.markdown(rows)
    assert "| all | 10 | 10 | +0.25 | +0.25 to +0.25 |" in text
    assert "| restart-carry-on | 5 | 5 | +0.50 | +0.50 to +0.50 |" in text
    assert "| compact-only | 5 | 5 | +0.00 | +0.00 to +0.00 |" in text
    assert "beats plain beyond noise: yes" in text and "no worse after a compaction alone: yes" in text
    # Each arm's continuity with its own 95% interval.
    assert "| hafiz | 10 (0 invalid) | 1.00 (1.00 to 1.00) |" in text
    assert re.search(r"\| plain \| 10 \(0 invalid\) \| 0\.75 \(0\.[5-7]\d to 0\.[89]\d\) \|", text), text


def test_run_writes_the_new_set_into_its_own_data_folder(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("HAFIZBENCH_HOME", raising=False)
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    assert bench.main(["run", "--set", "heldout-449", "--runs", "4", "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "48 runs planned" in out and str(tmp_path / "nexika-bench" / "hafiz" / "v2-449") in out
    assert "loans-compact" not in out and "holds-compact__plain__r4" in out


def test_the_dry_run_of_the_set_shows_what_it_should_cost(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("HAFIZBENCH_HOME", str(tmp_path))
    assert bench.main(["run", "--set", "heldout-449", "--runs", "1", "--dry-run"]) == 0
    assert "12 runs planned" in capsys.readouterr().out


def test_a_set_that_does_not_exist_is_refused(capsys):
    with pytest.raises(SystemExit):
        bench.main(["run", "--set", "nope", "--dry-run"])
    assert "nope" in capsys.readouterr().err


if __name__ == "__main__":
    sys.exit(pytest.main([__file__]))
