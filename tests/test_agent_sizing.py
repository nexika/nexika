"""benchmarks/agent/sizing.py: how many paired task-runs a paid A/B run needs (#395, #450)."""

import csv
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "benchmarks" / "agent"))

import sizing  # noqa: E402

FIELDS = ("instance_id", "difficulty", "arm", "run", "valid", "resolved", "regression", "cost_usd")


def _csv(path, rows):
    with open(path, "w", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=FIELDS)
        writer.writeheader()
        for task, difficulty, arm, run, resolved, regression, cost in rows:
            writer.writerow({"instance_id": task, "difficulty": difficulty, "arm": arm, "run": run,
                             "valid": "True", "resolved": str(resolved), "regression": str(regression),
                             "cost_usd": cost})
    return path


def test_pairs_needed_follows_the_mcnemar_formula():
    # (1.96 * sqrt(0.11) + 0.8416 * sqrt(0.11 - 0.05**2))**2 / 0.05**2 = 342.98
    assert sizing.pairs_needed(0.11, 0.05) == 343


def test_a_smaller_gain_needs_more_pairs():
    assert sizing.pairs_needed(0.11, 0.03) > sizing.pairs_needed(0.11, 0.05) > sizing.pairs_needed(0.11, 0.08)


def test_a_gain_larger_than_the_discordance_is_refused():
    with pytest.raises(ValueError):
        sizing.pairs_needed(0.02, 0.05)


def test_power_at_the_sized_number_is_eighty_percent():
    assert sizing.power(343, 0.11, 0.05) == pytest.approx(0.80, abs=0.005)


def test_noninferiority_pairs_with_no_true_change():
    # (1.96 + 0.8416)**2 * 0.11 / 0.05**2 = 345.4
    assert sizing.noninferiority_pairs(0.11, 0.05) == 346


def test_a_repeated_run_counts_for_less_than_a_new_task():
    assert sizing.effective_pairs([1, 1], icc=0.2) == pytest.approx(2.0)
    assert sizing.effective_pairs([2], icc=0.2) == pytest.approx(2 / 1.2)
    assert sizing.effective_pairs([2], icc=0.0) == pytest.approx(2.0)


def test_smallest_design_uses_new_tasks_first():
    assert sizing.smallest_design(133, pool=305, icc=0.2) == (133, 133)


def test_smallest_design_repeats_some_tasks_once_the_pool_runs_out():
    # 248 tasks once and 57 twice: 248 + 57 * 2 / 1.2 = 343 effective pairs.
    assert sizing.smallest_design(343, pool=305, icc=0.2) == (305, 362)


def test_smallest_design_says_when_repeats_cannot_reach_the_target():
    # With icc 0.5, repeats of 10 tasks can never be worth more than 20 new tasks.
    assert sizing.smallest_design(25, pool=10, icc=0.5, max_runs=50) is None


def test_discordance_counts_each_side_and_skips_a_difficulty(tmp_path):
    a = _csv(tmp_path / "a.csv", [
        ("t1", "hard", "A", 1, False, False, 0.1),
        ("t2", "hard", "A", 1, True, False, 0.1),
        ("t3", "hard", "A", 1, True, True, 0.1),
        ("t4", "easy", "A", 1, False, False, 0.1),
    ])
    b = _csv(tmp_path / "b.csv", [
        ("t1", "hard", "B", 1, True, False, 0.3),
        ("t2", "hard", "B", 1, True, False, 0.3),
        ("t3", "hard", "B", 1, False, False, 0.3),
        ("t4", "easy", "B", 1, True, False, 0.3),
    ])
    rows_a = sizing.load(a, "A", skip=("easy",))
    rows_b = sizing.load(b, "B", skip=("easy",))
    assert sizing.discordance(rows_a, rows_b, "resolved") == {"pairs": 3, "b_only": 1, "a_only": 1}
    assert sizing.discordance(rows_a, rows_b, "regression") == {"pairs": 3, "b_only": 0, "a_only": 1}
    assert sizing.mean_cost(rows_b) == pytest.approx(0.3)


def test_discordance_pairs_runs_by_number(tmp_path):
    a = _csv(tmp_path / "a.csv", [("t1", "hard", "A", 1, False, False, 0.1),
                                  ("t1", "hard", "A", 2, True, False, 0.1)])
    b = _csv(tmp_path / "b.csv", [("t1", "hard", "B", 1, True, False, 0.1),
                                  ("t1", "hard", "B", 2, True, False, 0.1)])
    counts = sizing.discordance(sizing.load(a, "A"), sizing.load(b, "B"), "resolved")
    assert counts == {"pairs": 2, "b_only": 1, "a_only": 0}


def test_plan_table_prices_each_target(capsys):
    sizing.main(["plan", "--psi", "0.11", "--gain", "5", "--pool", "305", "--icc", "0.2",
                 "--cost", "0.069", "--cost", "0.125"])
    out = capsys.readouterr().out
    assert "| +5 pts | 343 | 305 | 362 |" in out
    assert "$70" in out


def test_blind_observe_shows_the_discordant_share_but_not_who_won(tmp_path, capsys):
    """The interim check (#395) re-sizes the run without seeing which arm is ahead."""
    a = _csv(tmp_path / "a.csv", [("t1", "hard", "A", 1, False, False, 0.1),
                                  ("t2", "hard", "A", 1, True, False, 0.1),
                                  ("t3", "hard", "A", 1, True, False, 0.1),
                                  ("t4", "hard", "A", 1, True, False, 0.1)])
    b = _csv(tmp_path / "b.csv", [("t1", "hard", "N", 1, True, False, 0.2),
                                  ("t2", "hard", "N", 1, True, False, 0.2),
                                  ("t3", "hard", "N", 1, True, False, 0.2),
                                  ("t4", "hard", "N", 1, True, False, 0.2),
                                  ("t1", "hard", "I", 1, True, True, 0.3),
                                  ("t2", "hard", "I", 1, False, False, 0.3),
                                  ("t3", "hard", "I", 1, True, False, 0.3),
                                  ("t4", "hard", "I", 1, True, False, 0.3)])
    sizing.main(["observe", f"{a}:A", f"{b}:N", f"{b}:I", "--blind"])
    out = capsys.readouterr().out
    assert "only" not in out
    assert "resolved: 4 pairs, discordant 0.250" in out          # N vs A
    assert "resolved: 4 pairs, discordant 0.500" in out          # I vs A
    assert "resolved, pooled: 8 pairs, discordant 0.375" in out
    assert "regression, pooled: 8 pairs, discordant 0.125" in out
    assert "$0.100" in out and "$0.200" in out and "$0.300" in out
