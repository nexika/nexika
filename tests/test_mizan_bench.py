"""The mizan benchmark (#466): replayed offline, how soon a failed CI run shows and whether the context
warning comes before auto-compact. benchmarks/mizan/bench.py prints the full report."""
from __future__ import annotations

import importlib.util
import json
import subprocess

import pytest
from conftest import PLUGINS

BENCH_DIR = PLUGINS.parent / "benchmarks" / "mizan"
spec = importlib.util.spec_from_file_location("mizan_bench", BENCH_DIR / "bench.py")
bench = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bench)
_collect_spec = importlib.util.spec_from_file_location("mizan_collect", BENCH_DIR / "collect.py")
collect = importlib.util.module_from_spec(_collect_spec)
_collect_spec.loader.exec_module(collect)
_spec = importlib.util.spec_from_file_location("nexika_secrets", PLUGINS.parent / "common" / "secrets.py")
common_secrets = importlib.util.module_from_spec(_spec)   # the shared one, not the standard library's
_spec.loader.exec_module(common_secrets)

HOUR = 3600


@pytest.fixture(scope="module")
def report():
    return bench.run()


def _session(points, compactions, window=1_000_000):
    return {"id": "s", "window": window, "end": points[-1][0] if points else 0,
            "points": points,
            "compactions": [{"t": t, "trigger": "auto", "pre_tokens": n} for t, n in compactions]}


def test_a_warning_before_auto_compact_counts_with_how_early_it_came():
    # #471: a share of the way to auto-compact, near 367K on a 1M window. 82 % at 100 s (fresh),
    # 87 % (mid) at 200 s, 93 % (full) at 300 s, auto-compact at 400 s
    session = _session([[100, 300_000], [200, 320_000], [300, 340_000]], [(400, 368_000)])
    [found] = bench.replay_context(session)["compactions"]
    assert found["warned"] and found["full"]
    assert found["lead_s"] == 200 and found["full_lead_s"] == 100
    assert found["level"] == "full" and found["percent"] == 93


def test_no_warning_when_auto_compact_comes_while_the_context_reads_fresh():
    session = _session([[100, 100_000], [200, 230_000]], [(250, 232_000)])
    [found] = bench.replay_context(session)["compactions"]
    assert not found["warned"] and found["lead_s"] is None and found["level"] == "fresh"
    assert found["percent"] == 63


def test_before_471_the_level_was_a_share_of_the_window():
    session = _session([[100, 300_000], [200, 360_000]], [(202, 368_000)])
    [before] = bench.replay_context(session, rule="before")["compactions"]
    [after] = bench.replay_context(session)["compactions"]
    assert (before["percent"], before["level"], before["warned"]) == (36, "fresh", False)
    assert (after["percent"], after["level"], after["warned"]) == (98, "full", True)


def test_each_compaction_only_counts_the_warnings_since_the_one_before():
    session = _session([[100, 340_000], [300, 50_000], [400, 200_000]], [(200, 340_000), (500, 210_000)])
    first, second = bench.replay_context(session)["compactions"]
    assert first["warned"] and not second["warned"]


def test_the_thresholds_come_from_mizans_own_settings():
    session = _session([[100, 200_000]], [(150, 200_000)])
    assert not bench.replay_context(session)["compactions"][0]["warned"]
    assert bench.replay_context(session, mid=50, full=90)["compactions"][0]["warned"]


def test_the_replay_ignores_this_machines_claude_code_settings(monkeypatch):
    monkeypatch.setenv("CLAUDE_CODE_AUTO_COMPACT_WINDOW", "1M")
    session = _session([[100, 340_000]], [(102, 368_000)])
    assert bench.replay_context(session)["compactions"][0]["full"]


def test_a_compaction_after_an_hour_with_no_reply_is_told_apart_from_one_at_the_limit():
    session = _session([[100, 360_000], [200, 230_000]], [(102, 368_000), (200 + 3300, 230_000)])
    at_limit, idle = bench.replay_context(session)["compactions"]
    assert at_limit["kind"] == "limit" and at_limit["idle_s"] == 2
    assert idle["kind"] == "idle" and idle["idle_s"] == 3300
    # the pane said idle compaction applies (200K or more) at the last reply before it
    assert idle["idle_noted"]


def test_what_if_tries_other_thresholds_on_the_same_sessions():
    sessions = [_session([[100, 300_000], [200, 360_000]], [(202, 368_000)]),
                _session([[100, 290_000]], [])]
    [found] = bench.what_if(sessions, [(70, 95)])
    assert found == {"mid": 70, "full": 95, "warned": 1, "compactions": 1, "leads_s": [102],
                     "full_warned": 1, "quiet_warned": 1, "quiet": 1}


def _run(run_id, sha, created, done, conclusion, jobs=(("test", "failure"),), event="pull_request"):
    stamp = bench.iso
    return {"databaseId": run_id, "name": "CI", "event": event, "headSha": sha, "workflowDatabaseId": 7,
            "createdAt": stamp(created), "startedAt": stamp(created + 5), "updatedAt": stamp(done),
            "conclusion": conclusion,
            "jobs": [{"id": run_id * 10 + i, "name": name, "conclusion": c, "startedAt": stamp(created + 10),
                      "completedAt": stamp(done)} for i, (name, c) in enumerate(jobs)]}


T0 = 1_800_000_000


def _ci_case(with_pr=True):
    green = _run(1, "a" * 40, T0, T0 + 300, "success", jobs=(("test", "success"),))
    red = _run(2, "b" * 40, T0 + 2 * HOUR, T0 + 2 * HOUR + 400, "failure",
               jobs=(("lint", "success"), ("test (py3.10)", "failure")))
    pr = {"number": 5, "createdAt": bench.iso(T0 - 60), "closedAt": None} if with_pr else None
    return {"id": 2, "branch": "feat/x", "event": "pull_request", "pr": pr, "runs": [red, green]}


@pytest.mark.parametrize("with_pr", [True, False])
def test_a_failed_run_shows_after_mizans_poll_and_a_tick(with_pr):
    found = bench.replay_ci(_ci_case(with_pr), gh_seconds=1.0)
    assert found["shown"], found
    # CI was seen running, so mizan polls every 45 s; then one 15 s tick to draw it
    assert 0 < found["latency_s"] <= 45 + 15 + 15 + 10
    assert found["jobs_right"]


def test_a_run_started_elsewhere_on_a_quiet_session_waits_for_the_slow_poll():
    """Nothing pushed from this session (a re-run, a push from another machine): after 10 quiet minutes
    mizan polls four times less often, so the run may start and end between two polls."""
    found = bench.replay_ci(_ci_case(), gh_seconds=1.0, pushed_here=False)
    assert found["shown"] and found["jobs_right"] is not None
    assert 0 < found["latency_s"] <= 4 * 90 + 15 + 15 + 10
    assert found["refreshes"] < bench.replay_ci(_ci_case(), gh_seconds=1.0)["refreshes"]


def test_the_ci_replay_runs_no_command(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError(f"a command ran: {args}")

    monkeypatch.setattr(subprocess, "run", refuse)
    monkeypatch.setattr(subprocess, "Popen", refuse)
    before = bench.forge.run_tool, bench.forge.time, bench.forge.on_remote_branch
    assert bench.replay_ci(_ci_case(), gh_seconds=1.0)["shown"]
    assert (bench.forge.run_tool, bench.forge.time, bench.forge.on_remote_branch) == before


def test_the_report_has_what_the_issue_asks_for(report):
    ctx, ci = report["context"], report["ci"]
    assert ctx["sessions"] >= 5 and ctx["compactions"] >= 5
    assert 0 <= ctx["warned"] <= ctx["compactions"]
    assert all("lead_s" in c and "percent" in c for c in ctx["rows"])
    assert ci["cases"] >= 10 and ci["median_s"] > 0
    assert ci["within"] <= ci["cases"] and ci["pass_line_s"] == 120
    assert ci["elsewhere"]["cases"] == ci["cases"] and ci["elsewhere"]["max_s"] >= ci["max_s"]
    # the honest count of real sessions with a CI failure on their branch while they were open
    assert set(ci["sessions"]) >= {"sessions", "with_branch", "failures_while_open"}
    assert report["pass_line"]["context"]["needed"] == 0.9
    # #471: the pass line counts the compactions at the size limit; the ones after an hour away are
    # reported apart, since nobody is there to see a warning
    assert set(ctx["kinds"]) == {"limit", "idle"}
    assert report["pass_line"]["context"]["counts"] == "limit"
    assert ctx["before"]["warned"] <= ctx["warned"] and "kinds" in ctx["before"]


def test_no_case_the_baseline_got_right_is_now_worse(report):
    baseline = json.loads(bench.BASELINE.read_text())
    lost = bench.regressions(report, baseline)
    assert not lost, "mizan did better on these before:\n" + "\n".join(lost)


def test_a_slower_case_and_a_lost_warning_are_reported(report):
    row = report["ci"]["rows"][0]
    slow = {"ci": {str(row["id"]): row["latency_s"] - 1},
            "warned": [r["id"] for r in report["context"]["rows"]]}
    lost = bench.regressions(report, slow)
    assert any(line.startswith(f"ci: run {row['id']}") for line in lost)
    if not all(r["warned"] for r in report["context"]["rows"]):
        assert any(line.startswith("context: ") for line in lost)
    assert bench.regressions(report, {}) == []


def test_markdown_shows_both_pass_lines(report):
    text = bench.markdown(report)
    assert "| A failed CI run shows within 2 minutes |" in text
    assert "| A context warning before auto-compact at the size limit |" in text
    assert "mizan 0.4.1" in text and "After an hour away" in text


ALLOWED_CONTEXT = {"rule", "collected", "window_source", "counts", "sessions", "id", "window", "end",
                   "points", "compactions", "t", "trigger", "pre_tokens"}


def _strings(value, path=""):
    if isinstance(value, dict):
        for k, v in value.items():
            yield from _strings(v, f"{path}.{k}")
            yield path, k
    elif isinstance(value, list):
        for v in value:
            yield from _strings(v, path)
    elif isinstance(value, str):
        yield path, value


def test_the_stored_sessions_hold_numbers_and_opaque_ids_only():
    data = json.loads((BENCH_DIR / "cases" / "context.json").read_text())
    for session in data["sessions"]:
        assert set(session) <= ALLOWED_CONTEXT, set(session) - ALLOWED_CONTEXT
        assert len(session["id"]) == 12 and int(session["id"], 16) >= 0
        for t, tokens in session["points"]:
            assert isinstance(t, (int, float)) and isinstance(tokens, int)
        for c in session["compactions"]:
            assert set(c) == {"t", "trigger", "pre_tokens"} and c["trigger"] in ("auto", "manual")
    text = json.dumps(data)
    assert not common_secrets.has_secret(text) and common_secrets.redact(text) == text
    assert "/home/" not in text and "/Users/" not in text
    for path in ("context.json", "ci.json"):
        raw = (BENCH_DIR / "cases" / path).read_text()
        assert "/home/" not in raw and not common_secrets.has_secret(raw)


def test_a_transcript_gives_only_its_timeline(tmp_path):
    lines = [
        {"type": "user", "timestamp": "2026-12-01T10:00:00Z", "sessionId": "zz-session", "isSidechain": False,
         "cwd": "/home/someone/secret-project", "message": {"role": "user", "content": "my private prompt"}},
        {"type": "assistant", "timestamp": "2026-12-01T10:00:30Z", "isSidechain": False,
         "message": {"id": "m1", "content": [{"type": "text", "text": "private answer"}],
                     "usage": {"input_tokens": 10, "cache_read_input_tokens": 1000,
                               "cache_creation_input_tokens": 90, "output_tokens": 5}}},
        {"type": "assistant", "timestamp": "2026-12-01T10:00:31Z", "isSidechain": False,   # same reply, split
         "message": {"id": "m1", "usage": {"input_tokens": 10, "cache_read_input_tokens": 1000,
                                           "cache_creation_input_tokens": 90, "output_tokens": 9}}},
        {"type": "assistant", "timestamp": "2026-12-01T10:00:40Z", "isSidechain": True,
         "message": {"id": "m2", "usage": {"input_tokens": 99999}}},
        {"type": "system", "subtype": "turn_duration", "timestamp": "2026-12-01T10:00:45Z"},
        {"type": "system", "subtype": "compact_boundary", "timestamp": "2026-12-01T10:01:00Z",
         "content": "Conversation compacted", "compactMetadata": {"trigger": "auto", "preTokens": 1100}},
    ]
    path = tmp_path / "zz-session.jsonl"
    path.write_text("\n".join(json.dumps(x) for x in lines) + "\nnot json\n")
    found = collect.timeline(path, window=1_000_000)
    assert found["points"] == [[30, 1100]]
    assert found["compactions"] == [{"t": 60, "trigger": "auto", "pre_tokens": 1100}]
    assert found["end"] == 60 and found["window"] == 1_000_000
    assert found["id"] == collect.case_id("zz-session") and len(found["id"]) == 12
    text = json.dumps(found)
    assert "private" not in text and "secret-project" not in text and "zz-session" not in text
