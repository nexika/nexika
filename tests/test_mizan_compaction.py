"""#471: mizan measures the context against the point where Claude Code auto-compacts, not the raw window.

Claude Code's rule, from its docs (model-config, settings-reference, env-vars, statusline; checked
29 Dec 2026): a native 1M window compacts on `auto` "near 400K", at "about 367K tokens"; `/autocompact 1M`
at "about 967K"; idle compaction from 200,000 tokens after about an hour away. The 33K between window and
point is inferred from those two documented pairs.
"""
from __future__ import annotations

import json
import sys

import pytest
from conftest import PLUGINS

if str(PLUGINS / "mizan") not in sys.path:
    sys.path.insert(0, str(PLUGINS / "mizan"))

from mizan import config, render, snapshot  # noqa: E402

try:  # the module is new in #471: before it exists, every test here fails on it rather than not running
    from mizan import compaction  # noqa: E402
except ImportError:  # pragma: no cover
    compaction = None

M = 1_000_000


def estimate(tokens, window, percent=None, **kw):
    kw.setdefault("env", {})
    kw.setdefault("settings", [])
    return compaction.estimate(tokens, window, percent, **kw)


# ---------------------------------------------------------------- the point itself

def test_a_1m_window_compacts_near_367k_by_default():
    found = estimate(280_000, M)
    assert found["compact_at"] == 367_000 and found["source"] == "auto"


def test_a_smaller_window_compacts_near_its_own_limit():
    found = estimate(100_000, 200_000)
    assert found["compact_at"] == 167_000 and found["source"] == "window"


@pytest.mark.parametrize("value,at", [
    ("1M", 967_000), ("1m", 967_000), ("500k", 467_000), ("500000", 467_000),
    ("50000", 67_000),     # below 100k: Claude Code treats it as the 100k minimum
    ("2000000", 967_000),  # capped at the model's window
])
def test_the_window_variable_moves_the_point(value, at):
    found = estimate(10_000, M, env={"CLAUDE_CODE_AUTO_COMPACT_WINDOW": value})
    assert found["compact_at"] == at and found["source"] == "env"


@pytest.mark.parametrize("value", ["lots", "", "auto", "-5"])
def test_a_window_variable_that_is_not_a_size_is_ignored(value):
    found = estimate(10_000, M, env={"CLAUDE_CODE_AUTO_COMPACT_WINDOW": value})
    assert found["compact_at"] == 367_000 and found["source"] == "auto"


def test_a_saved_window_for_the_model_beats_the_top_level_one_and_higher_files_win():
    local = {"autoCompactWindow": 600_000}
    user = {"autoCompactWindow": 500_000, "modelSettings": {"claude-opus-5-5": {"autoCompactWindow": "1M"}}}
    assert estimate(1, M, settings=[local, user])["compact_at"] == 567_000
    found = estimate(1, M, settings=[{}, user], model="claude-opus-5-5")
    assert found["compact_at"] == 967_000 and found["source"] == "setting"
    assert estimate(1, M, settings=[{}, user], model="claude-sonnet-5-6")["compact_at"] == 467_000


def test_a_saved_window_for_an_unknown_model_counts_only_when_every_model_agrees():
    same = {"modelSettings": {"a": {"autoCompactWindow": 1_000_000}, "b": {"autoCompactWindow": "1m"}}}
    assert estimate(1, M, settings=[same])["compact_at"] == 967_000
    differ = {"modelSettings": {"a": {"autoCompactWindow": 1_000_000}, "b": {"autoCompactWindow": 500_000}}}
    assert estimate(1, M, settings=[differ])["source"] == "auto"


def test_the_variable_beats_the_settings():
    found = estimate(1, M, env={"CLAUDE_CODE_AUTO_COMPACT_WINDOW": "300k"},
                     settings=[{"autoCompactWindow": 900_000}])
    assert found["compact_at"] == 267_000


def test_the_percent_override_compacts_earlier_and_widens_the_default_1m_window():
    # documented: "On native 1M models outside cloud sessions, it makes the default window 1M"
    assert estimate(1, M, env={"CLAUDE_AUTOCOMPACT_PCT_OVERRIDE": "50"})["compact_at"] == 500_000
    both = {"CLAUDE_AUTOCOMPACT_PCT_OVERRIDE": "50", "CLAUDE_CODE_AUTO_COMPACT_WINDOW": "400k"}
    found = estimate(1, M, env=both)
    assert found["compact_at"] == 200_000
    # higher values "stop at its default threshold"
    assert estimate(1, 200_000, env={"CLAUDE_AUTOCOMPACT_PCT_OVERRIDE": "100"})["compact_at"] == 167_000


@pytest.mark.parametrize("env,settings", [({"DISABLE_AUTO_COMPACT": "1"}, []),
                                          ({"DISABLE_COMPACT": "true"}, []),
                                          ({}, [{"autoCompactEnabled": False}])])
def test_with_auto_compact_off_there_is_no_point_and_no_idle_compaction(env, settings):
    found = estimate(300_000, M, env=env, settings=settings)
    assert found["compact_at"] is None and found["source"] == "off" and found["idle_at"] is None


def test_claude_codes_own_share_of_the_auto_compact_window_is_used_when_it_reports_one():
    """Since v2.1.336 the status line's used_percentage is a share of the auto-compact window."""
    found = estimate(280_000, M, 70.0)
    assert found["compact_at"] == 367_000 and found["source"] == "reported"
    found = estimate(250_000, M, 50.0)                 # a 500K window set with --autocompact
    assert found["compact_at"] == 467_000 and found["source"] == "reported"
    # a share of the whole window (the mod, older Claude Code) says nothing about the point
    assert estimate(280_000, M, 28.0)["source"] == "auto"


def test_nothing_known_means_no_estimate():
    assert estimate(None, None) == {"compact_at": None, "source": "unknown", "window_size": None,
                                    "idle_at": None}
    assert estimate(50_000, None)["compact_at"] is None


IDLE = "CLAUDE_CODE_IDLE_COMPACT_MIN_TOKENS"


@pytest.mark.parametrize("env,settings,idle", [({}, [], 200_000),
                                               ({IDLE: "150000"}, [], 150_000),
                                               ({IDLE: "50000"}, [], 100_000),
                                               ({IDLE: "x"}, [], 200_000),
                                               ({}, [{"idleCompaction": False}], None)])
def test_idle_compaction_starts_at_200k_unless_moved_or_off(env, settings, idle):
    assert estimate(1, M, env=env, settings=settings)["idle_at"] == idle


def test_no_idle_point_when_the_conversation_compacts_before_it():
    assert estimate(1, 200_000)["idle_at"] is None


# ---------------------------------------------------------------- reading Claude Code's settings

def test_settings_are_read_highest_first_and_a_broken_file_is_skipped(tmp_path):
    home, project = tmp_path / "claude", tmp_path / "project"
    (home).mkdir()
    (project / ".claude").mkdir(parents=True)
    (home / "settings.json").write_text(json.dumps({"autoCompactWindow": 500_000}))
    (project / ".claude" / "settings.json").write_text("{not json")
    (project / ".claude" / "settings.local.json").write_text(json.dumps({"autoCompactWindow": 700_000}))
    found = compaction.read_settings(str(project), {"CLAUDE_CONFIG_DIR": str(home)},
                                     managed=str(tmp_path / "none.json"))
    assert found == [{"autoCompactWindow": 700_000}, {"autoCompactWindow": 500_000}]


def test_a_variable_set_in_a_settings_files_env_block_counts_and_the_higher_file_wins():
    settings = [{"env": {"CLAUDE_CODE_AUTO_COMPACT_WINDOW": "600k"}},
                {"env": {"CLAUDE_CODE_AUTO_COMPACT_WINDOW": "1M", "DISABLE_COMPACT": "0"}}, {"env": "junk"}]
    assert compaction.settings_env(settings) == {"CLAUDE_CODE_AUTO_COMPACT_WINDOW": "600k",
                                                 "DISABLE_COMPACT": "0"}


# ---------------------------------------------------------------- what mizan shows

@pytest.fixture
def no_claude_settings(monkeypatch, tmp_path):
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude-config"))
    monkeypatch.setattr(compaction, "MANAGED", str(tmp_path / "managed.json"))
    for name in ("CLAUDE_CODE_AUTO_COMPACT_WINDOW", "CLAUDE_AUTOCOMPACT_PCT_OVERRIDE", "DISABLE_AUTO_COMPACT",
                 "DISABLE_COMPACT", "CLAUDE_CODE_IDLE_COMPACT_MIN_TOKENS"):
        monkeypatch.delenv(name, raising=False)


def test_the_default_levels_are_a_share_of_the_way_to_compaction(no_claude_settings):
    assert config.thresholds() == (85.0, 90.0)


@pytest.mark.parametrize("tokens,percent,level", [(290_000, 79, "fresh"), (320_000, 87, "mid"),
                                                  (340_000, 93, "full")])
def test_the_level_is_the_share_of_the_way_to_auto_compact(no_claude_settings, tmp_path, tokens, percent,
                                                           level):
    given = {"percent": tokens / 10_000, "tokens": tokens, "window": M}
    found = snapshot.context_view(given, cwd=str(tmp_path))
    assert (found["percent"], found["level"]) == (percent, level)
    assert found["compact_at"] == 367_000 and found["source"] == "auto"
    assert found["window_percent"] == round(tokens / 10_000)


def test_without_tokens_the_mods_share_of_the_window_still_finds_the_point(no_claude_settings, tmp_path):
    found = snapshot.context_view({"percent": 30, "window": M}, cwd=str(tmp_path))
    assert found["tokens"] == 300_000 and found["percent"] == 82


def test_without_a_window_the_reported_share_is_shown_as_it_is(no_claude_settings, tmp_path):
    found = snapshot.context_view({"percent": 52}, cwd=str(tmp_path))
    assert found["percent"] == 52 and found["compact_at"] is None and found["level"] == "fresh"


def test_the_status_line_shares_meaning_is_read_as_claude_code_reports_it(no_claude_settings, tmp_path):
    raw = {"session_id": "s1", "model": {"id": "claude-opus-5-5"}, "cwd": str(tmp_path),
           "context_window": {"used_percentage": 70.0, "total_input_tokens": 280_000,
                              "context_window_size": M}}
    p = snapshot.normalize(raw)
    assert p["model"] == "claude-opus-5-5"
    found = snapshot.context_view(p["context"], model=p["model"], cwd=str(tmp_path))
    assert found["source"] == "reported" and found["percent"] == 76


def test_the_pane_says_how_far_to_auto_compact_and_when_idle_compaction_applies(no_claude_settings, tmp_path):
    context = snapshot.context_view({"tokens": 250_000, "window": M}, cwd=str(tmp_path))
    text = " ".join(seg["text"] for section in render.detail({"context": context}, "en")
                    for seg in section.get("lines", []))
    assert "68% of the way to auto-compact" in text and "367,000" in text and "1,000,000" in text
    assert "idle" in text.lower() and "200,000" in text


def test_the_process_environment_beats_the_settings_env_block(no_claude_settings, tmp_path, monkeypatch):
    (tmp_path / ".claude").mkdir()
    block = {"env": {"CLAUDE_CODE_AUTO_COMPACT_WINDOW": "500k"}}
    (tmp_path / ".claude" / "settings.json").write_text(json.dumps(block))
    given = {"tokens": 233_500, "window": M}
    assert snapshot.context_view(given, cwd=str(tmp_path))["compact_at"] == 467_000
    monkeypatch.setenv("CLAUDE_CODE_AUTO_COMPACT_WINDOW", "1M")
    assert snapshot.context_view(given, cwd=str(tmp_path))["compact_at"] == 967_000


def test_the_pane_says_when_auto_compact_is_off(no_claude_settings, tmp_path, monkeypatch):
    monkeypatch.setenv("DISABLE_AUTO_COMPACT", "1")
    context = snapshot.context_view({"tokens": 250_000, "window": M}, cwd=str(tmp_path))
    assert context["percent"] == 25
    text = " ".join(seg["text"] for section in render.detail({"context": context}, "ar")
                    for seg in section.get("lines", []))
    assert "25%" in text
