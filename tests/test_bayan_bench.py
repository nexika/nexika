"""bayan's blind reader test (#461): prompts, the two arms, the blind pairs and the score.
benchmarks/bayan/bench.py runs it; these tests need no model calls."""
from __future__ import annotations

import importlib.util
import json

import pytest
from conftest import PLUGINS

BENCH_DIR = PLUGINS.parent / "benchmarks" / "bayan"
spec = importlib.util.spec_from_file_location("bayan_bench", BENCH_DIR / "bench.py")
bench = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bench)

HEADER = "id\tlang\turl\tsource\tlicense\tauthor\ttopic\ttext\n"


def write_prompts(tmp_path, rows):
    path = tmp_path / "prompts.tsv"
    path.write_text(HEADER + "".join("\t".join(r) + "\n" for r in rows), encoding="utf-8")
    return path


ROW_EN = ["en01", "en", "https://stackoverflow.com/q/1", "Stack Overflow", "CC BY-SA 4.0", "someone", "git",
          "Why does git rebase rewrite history?\\nI thought it only moved commits."]
ROW_AR = ["ar01", "ar", "https://example.org/q/2", "Forum", "unknown", "", "python",
          "ما الفرق بين القائمة والمجموعة في بايثون؟"]


# ---------------------------------------------------------------- prompts


def test_prompts_load_with_their_source_and_real_newlines(tmp_path):
    prompts = bench.load_prompts(write_prompts(tmp_path, [ROW_EN, ROW_AR]))
    assert [p["id"] for p in prompts] == ["en01", "ar01"]
    assert prompts[0]["text"] == "Why does git rebase rewrite history?\nI thought it only moved commits."
    assert prompts[1]["lang"] == "ar" and prompts[0]["license"] == "CC BY-SA 4.0"


@pytest.mark.parametrize("bad", [
    [ROW_EN, ROW_EN],                                   # the same id twice
    [ROW_EN[:2] + ["not-a-url"] + ROW_EN[3:]],          # a source must be a link
    [ROW_EN[:1] + ["fr"] + ROW_EN[2:]],                 # only en and ar
    [ROW_EN[:7] + [""]],                                # no question
])
def test_a_bad_prompt_row_stops_the_run(tmp_path, bad):
    with pytest.raises(SystemExit):
        bench.load_prompts(write_prompts(tmp_path, bad))


def test_the_real_set_has_ten_english_prompts_and_all_or_none_of_the_arabic_ones():
    prompts = bench.load_prompts()
    assert sum(p["lang"] == "en" for p in prompts) == 10
    assert sum(p["lang"] == "ar" for p in prompts) in (0, 10)  # 0 until they are chosen (README.md)


def test_no_paid_run_starts_while_a_language_is_short_of_prompts(tmp_path, monkeypatch):
    monkeypatch.setattr(bench, "load_prompts", lambda: [{"id": f"en{n}", "lang": "en"} for n in range(10)])
    monkeypatch.setattr(bench, "run_all", lambda *a: pytest.fail("a paid run started"))
    with pytest.raises(SystemExit, match="ar: 0 of 10"):
        bench.main(["--out", str(tmp_path / "out"), "gen", "--model", "sonnet", "--budget", "1"])


# ---------------------------------------------------------------- the two arms


CFG = {"model": "sonnet", "run_budget": 0.25, "bayan_dir": "/x/bayan", "claude_bin": "claude"}


def test_both_arms_get_the_same_command_except_the_plugin():
    plain = bench.claude_cmd("Why?", "plain", CFG)
    with_bayan = bench.claude_cmd("Why?", "bayan", CFG)
    assert "--plugin-dir" not in plain
    i = with_bayan.index("--plugin-dir")
    assert with_bayan[i + 1] == "/x/bayan"
    assert with_bayan[:i] + with_bayan[i + 2:] == plain
    for flag in ("--tools", "--strict-mcp-config", "--no-session-persistence", "--max-budget-usd"):
        assert flag in plain
    assert plain[plain.index("--tools") + 1] == ""  # answers in prose: no web search, no files


def test_an_unknown_arm_is_refused():
    with pytest.raises(ValueError):
        bench.claude_cmd("Why?", "lawha", CFG)


def test_the_run_never_sees_the_users_own_setup(tmp_path, monkeypatch):
    monkeypatch.setenv("CLAUDECODE", "1")
    monkeypatch.setenv("NEXIKA_BACKGROUND", "1")
    monkeypatch.setenv("BAYAN_LEVEL", "no-code")
    env = bench.run_env(tmp_path)
    assert env["CLAUDE_CONFIG_DIR"].startswith(str(tmp_path))
    assert env["NEXIKA_HOME"].startswith(str(tmp_path)) and env["BAYAN_HOME"].startswith(str(tmp_path))
    assert env["BAYAN_LEVEL"] == "developer"
    assert "CLAUDECODE" not in env and "NEXIKA_BACKGROUND" not in env


BUILTIN = [{"name": "cc-plugin-verbs", "path": "builtin", "source": "cc-plugin-verbs@builtin"}]


def stream(plugins, result="An answer.", cost=0.01, is_error=False):
    lines = [
        {"type": "system", "subtype": "init", "model": "claude-sonnet-5-5",
         "plugins": BUILTIN + [{"name": p, "path": f"/x/{p}"} for p in plugins]},
        {"type": "assistant", "message": {"content": [{"type": "text", "text": result}]}},
        {"type": "result", "subtype": "success", "is_error": is_error, "result": result,
         "total_cost_usd": cost, "num_turns": 1},
    ]
    return "\n".join(json.dumps(x) for x in lines) + "\nnot json\n"


def test_a_stream_gives_the_answer_the_cost_and_the_plugins_loaded():
    meta = bench.parse_stream(stream(["bayan"], cost=0.02))
    assert meta["result"] == "An answer." and meta["cost_usd"] == 0.02
    assert meta["plugins"] == ["bayan"] and meta["model"] == "claude-sonnet-5-5"
    # Claude Code's own plugins are part of "Claude Code alone": recorded, never compared
    assert meta["builtin_plugins"] == ["cc-plugin-verbs"]


@pytest.mark.parametrize("arm,plugins,kw,valid", [
    ("bayan", ["bayan"], {}, True),
    ("plain", [], {}, True),
    ("bayan", [], {}, False),                  # bayan didn't load: the pair would compare plain with plain
    ("plain", ["bayan"], {}, False),           # the user's plugins leaked into the plain arm
    ("plain", ["haris"], {}, False),
    ("bayan", ["bayan", "haris"], {}, False),  # anything besides bayan
    ("plain", [], {"result": ""}, False),
    ("plain", [], {"is_error": True}, False),
])
def test_only_a_run_with_exactly_its_arms_plugins_counts(arm, plugins, kw, valid):
    ok, reason = bench.check_run(bench.parse_stream(stream(plugins, **kw)), arm)
    assert ok is valid, reason


def test_the_runs_stop_before_the_budget_is_spent(tmp_path):
    calls = []

    def fake_run(prompt, arm, cfg, out):
        calls.append((prompt["id"], arm))
        return {"valid": True, "cost_usd": 0.10}

    prompts = [{"id": f"en{n:02d}", "lang": "en", "text": "q"} for n in range(1, 11)]
    spent = bench.run_all(prompts, {**CFG, "budget": 0.45, "run_budget": 0.10}, tmp_path, run=fake_run)
    assert len(calls) == 4 and spent == pytest.approx(0.40)  # a fifth run could pass $0.45


def test_runs_already_done_are_not_paid_for_again(tmp_path):
    prompts = [{"id": "en01", "lang": "en", "text": "q"}]
    for arm in bench.ARMS:
        out = tmp_path / "runs" / f"en01-{arm}"
        out.mkdir(parents=True)
        (out / "meta.json").write_text(json.dumps({"valid": True, "cost_usd": 0.05}))

    def fake_run(*args):
        raise AssertionError("ran again")

    assert bench.run_all(prompts, {**CFG, "budget": 1.0}, tmp_path, run=fake_run) == 0


# ---------------------------------------------------------------- blind pairs


def test_each_pair_hides_which_answer_is_bayans_and_the_key_is_stable():
    ids = [f"en{n:02d}" for n in range(1, 21)]
    key = bench.assign(ids, seed=461)
    assert key == bench.assign(ids, seed=461)
    assert all(sorted(key[i].values()) == ["bayan", "plain"] for i in ids)
    firsts = [key[i]["x"] for i in ids]
    assert 0 < firsts.count("bayan") < len(ids)  # not always on the same side


def test_the_page_data_carries_no_arm_names(tmp_path):
    prompts = [{"id": "en01", "lang": "en", "text": "Why?", "url": "https://stackoverflow.com/q/1",
                "source": "Stack Overflow"}]
    answers = {("en01", "plain"): "Plain answer.", ("en01", "bayan"): "Bayan answer."}
    pairs = bench.page_pairs(prompts, answers, {"en01": {"x": "bayan", "y": "plain"}})
    assert pairs == [{"id": "en01", "lang": "en", "question": "Why?", "url": "https://stackoverflow.com/q/1",
                      "source": "Stack Overflow", "x": "Bayan answer.", "y": "Plain answer."}]
    assert "bayan" not in json.dumps({k: v for k, v in pairs[0].items() if k not in ("x", "y")})


# ---------------------------------------------------------------- score


def test_wilson_interval():
    lo, hi = bench.wilson(18, 30)
    assert lo == pytest.approx(0.423, abs=0.002) and hi == pytest.approx(0.754, abs=0.002)
    assert bench.wilson(0, 0) == (0.0, 1.0)


KEY = {"en01": {"x": "bayan", "y": "plain"}, "ar01": {"x": "plain", "y": "bayan"}}
LANGS = {"en01": "en", "ar01": "ar"}


def judge(name, votes):
    return {"judge": name, "votes": votes}


def test_score_counts_bayan_wins_ties_and_wrong_flags_per_language():
    votes = [
        judge("a", {"en01": {"pick": "x"}, "ar01": {"pick": "y", "wrong": ["x"]}}),
        judge("b", {"en01": {"pick": "y"}, "ar01": {"pick": "tie"}}),
        judge("c", {"en01": {"pick": "x", "wrong": ["x", "y"]}}),
    ]
    report = bench.score(votes, KEY, LANGS)
    assert (report["bayan"], report["plain"], report["ties"]) == (3, 1, 1)
    assert report["rate"] == pytest.approx(0.75)
    assert report["by_lang"]["en"]["bayan"] == 2 and report["by_lang"]["ar"]["bayan"] == 1
    assert report["wrong"] == {"bayan": 1, "plain": 2}
    assert report["judges"] == 3


def test_the_pass_line_needs_60_percent_of_at_least_30_votes_and_the_guardrail():
    win = {"en01": {"pick": "x"}}
    lose = {"en01": {"pick": "y"}}
    votes = [judge(f"j{n}", win) for n in range(18)] + [judge(f"k{n}", lose) for n in range(12)]
    report = bench.score(votes, KEY, LANGS)
    assert report["rate"] == pytest.approx(0.6) and report["passes"] is True
    assert report["beats_noise"] is False  # 18 of 30: the interval still includes 50%
    too_few = bench.score(votes[:17] + votes[18:29], KEY, LANGS)
    assert too_few["passes"] is False  # 28 decided votes
    flagged = [judge("w", {"en01": {"pick": "tie", "wrong": ["x"]}})]
    assert bench.score(votes + flagged, KEY, LANGS)["passes"] is False  # bayan flagged wrong more often


def test_a_vote_on_an_unknown_pair_or_with_a_bad_pick_is_left_out():
    votes = [judge("a", {"zz99": {"pick": "x"}, "en01": {"pick": "left"}, "ar01": {"pick": "y"}})]
    report = bench.score(votes, KEY, LANGS)
    assert (report["bayan"], report["plain"], report["ties"], report["skipped"]) == (1, 0, 0, 2)


def test_a_results_code_from_a_judge_without_an_account_reads_back():
    sent = judge("someone", {"en01": {"pick": "x"}})
    code = bench.encode_code(sent)
    assert bench.decode_code(code) == sent
    assert bench.decode_code("  " + code + "\n") == sent
    with pytest.raises(ValueError):
        bench.decode_code("not a code")


def test_the_page_gets_the_pairs_as_data_never_as_markup():
    pairs = [{"id": "en01", "lang": "en", "question": "Why </script><b>?", "url": "https://x", "source": "S",
              "x": "a", "y": "b"}]
    page = bench.build_page(pairs)
    assert "/*PAIRS*/[]" not in page and "</script><b>" not in page
    assert "Why \\u003c/script>\\u003cb>?" in page
    assert bench.build_page([]).count("const PAIRS = [];") == 1
