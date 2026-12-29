"""barq's guardrail run (#452): barq on against barq off on the agent benchmark's tasks.
benchmarks/barq/compare.py reads the runs and says whether barq saves tokens with the same outcome;
benchmarks/barq/latency.py times barq's and siyaq's hooks."""
from __future__ import annotations

import csv
import importlib.util
import json

import pytest
from conftest import PLUGINS

BENCH_DIR = PLUGINS.parent / "benchmarks" / "barq"


def _load(name):
    spec = importlib.util.spec_from_file_location(f"barq_{name}", BENCH_DIR / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


compare = _load("compare")
latency = _load("latency")


def _row(task, arm, tokens, resolved=True, regression=False, valid=True, cost=0.1):
    return {"instance_id": task, "arm": arm, "run": "1", "valid": str(valid), "resolved": str(resolved),
            "regression": str(regression), "cost_usd": str(cost), "input_tokens": "0",
            "output_tokens": "0", "cache_read_tokens": str(tokens), "cache_write_tokens": "0"}


def _write(tmp_path, rows):
    path = tmp_path / "results.csv"
    with open(path, "w", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    return path


def test_twenty_percent_fewer_tokens_passes_the_token_line(tmp_path):
    rows = []
    for n in range(40):
        rows += [_row(f"t{n}", "A", 100_000 + n * 1000), _row(f"t{n}", "barq", (100_000 + n * 1000) * 0.8)]
    result = compare.compare(compare.load(_write(tmp_path, rows)))
    assert result["tasks"] == 40
    assert result["saving"] == pytest.approx(0.2)
    lo, hi = result["saving_ci"]
    assert lo == pytest.approx(0.2) and hi == pytest.approx(0.2)
    assert result["tokens_pass"] and result["guardrail_holds"]


def test_invalid_runs_and_unpaired_tasks_are_left_out(tmp_path):
    rows = [_row("t1", "A", 100), _row("t1", "barq", 100),
            _row("t2", "A", 100), _row("t2", "barq", 1, valid=False),
            _row("t3", "A", 100)]
    result = compare.compare(compare.load(_write(tmp_path, rows)))
    assert result["tasks"] == 1 and result["saving"] == 0
    assert not result["tokens_pass"]


def test_losing_tasks_beyond_noise_breaks_the_guardrail(tmp_path):
    rows = []
    for n in range(40):
        rows += [_row(f"t{n}", "A", 100), _row(f"t{n}", "barq", 50, resolved=n % 4 == 0)]
    result = compare.compare(compare.load(_write(tmp_path, rows)))
    assert result["tokens_pass"]
    assert result["resolved_ci"][1] < 0
    assert not result["guardrail_holds"]


def test_more_regressions_beyond_noise_breaks_the_guardrail(tmp_path):
    rows = []
    for n in range(40):
        rows += [_row(f"t{n}", "A", 100), _row(f"t{n}", "barq", 50, regression=n % 2 == 0)]
    result = compare.compare(compare.load(_write(tmp_path, rows)))
    assert result["regression_ci"][0] > 0 and not result["guardrail_holds"]


def test_the_report_names_the_verdict_and_the_cost_per_solved_task(tmp_path):
    rows = []
    for n in range(10):
        rows += [_row(f"t{n}", "A", 100, cost=0.2), _row(f"t{n}", "barq", 100, cost=0.1)]
    text = compare.markdown(compare.compare(compare.load(_write(tmp_path, rows))))
    assert "fewer tokens per task" in text and "Cost per solved task" in text
    assert "$0.20" in text and "$0.10" in text
    assert "does not pass" in text  # 0% saving


def test_spent_counts_every_attempt(tmp_path):
    run = tmp_path / "runs" / "t1__A__r1"
    (run / "attempts" / "1").mkdir(parents=True)
    (run / "meta.json").write_text(json.dumps({"cost_usd": 0.25}))
    (run / "attempts" / "1" / "meta.json").write_text(json.dumps({"cost_usd": 0.5}))
    (tmp_path / "runs" / "t2__barq__r1").mkdir()
    (tmp_path / "runs" / "t2__barq__r1" / "meta.json").write_text(json.dumps({"cost_usd": None}))
    assert compare.spent(tmp_path) == pytest.approx(0.75)


def test_barq_calls_count_runs_where_the_agent_ran_barq(tmp_path):
    def stream(name, commands):
        run = tmp_path / "runs" / name
        run.mkdir(parents=True)
        events = [{"type": "assistant", "message": {"content": [
            {"type": "tool_use", "name": "Bash", "input": {"command": c}}]}} for c in commands]
        (run / "stream.jsonl").write_text("\n".join(json.dumps(e) for e in events) + "\nnot json\n")
    stream("django__django-1__barq__r1", ["ls", "barq run:test"])
    stream("django__django-2__barq__r1", ["pytest -q"])
    stream("django__django-1__A__r1", ["cat embarqued.txt"])
    assert compare.barq_use(tmp_path) == {"A": (0, 1), "barq": (1, 2)}


def test_latency_times_each_hook_and_every_run_succeeds():
    results = latency.measure(runs=2, hooks=latency.HOOKS[:2])
    assert [r["hook"] for r in results] == [h[0] for h in latency.HOOKS[:2]]
    for r in results:
        assert r["median_ms"] > 0 and r["max_ms"] >= r["median_ms"]
    assert "| Hook |" in latency.markdown(results)


def test_latency_covers_every_barq_and_siyaq_hook():
    wanted = {(plugin, event) for plugin in ("barq", "siyaq")
              for event in json.loads((PLUGINS / plugin / "hooks" / "hooks.json").read_text())["hooks"]}
    assert wanted <= {(h[1], h[2]) for h in latency.HOOKS}
