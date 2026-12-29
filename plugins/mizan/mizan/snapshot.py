"""One reading of the session's balance: the nexika.mizan/1 snapshot.

The input is what only the session knows (context, cost, running agents, tasks), either from the
mod or from Claude Code's status line JSON; mizan adds git, gh/glab (cached), the device, and what
the other plugins published (haris, itqan, tabib, lawha, amin, manar, barq, prof). The context level is a
share of the way to where Claude Code auto-compacts (#471, compaction.py): fresh under 85 %, mid 85-90 %, full
above 90 % (context_mid and context_full in config.json move them).
"""
from __future__ import annotations

import datetime
import math
import os
import time

from . import __version__, compaction, config, device, family, forge, gitinfo, i18n, render, status, tasks

SCHEMA = "nexika.mizan/1"
MOD_FRESH = 120  # seconds: the mod publishes every 15 s while it runs


def context_level(percent: float) -> str:
    mid, full = config.thresholds()
    return "full" if percent > full else "mid" if percent >= mid else "fresh"


def _number(value) -> float | None:
    try:
        return float(value) if value is not None and value != "" else None
    except (TypeError, ValueError):
        return None


def _list(value) -> list:
    """A list from another plugin's file, or [] when it holds something else (#394)."""
    return value if isinstance(value, list) else []


def normalize(raw: dict) -> dict:
    """The mod's payload as is; Claude Code's status line JSON mapped onto the same fields."""
    raw = raw if isinstance(raw, dict) else {}
    if "session_id" in raw or "context_window" in raw or "workspace" in raw:
        window = raw.get("context_window") or {}
        cost = raw.get("cost") or {}
        return {"session": raw.get("session_id", ""), "transcript": raw.get("transcript_path", ""),
                "cwd": (raw.get("workspace") or {}).get("current_dir") or raw.get("cwd", ""),
                "context": {"percent": window.get("used_percentage"),
                            "tokens": window.get("total_input_tokens"),
                            "window": window.get("context_window_size")},
                "cost": {"usd": cost.get("total_cost_usd")}, "agents": [], "tasks": None,
                "source": "statusline", "model": str((raw.get("model") or {}).get("id") or "")}
    return {"session": raw.get("session", ""), "transcript": raw.get("transcript", ""),
            "cwd": raw.get("cwd", ""), "context": raw.get("context") or {}, "cost": raw.get("cost") or {},
            "agents": raw.get("agents") or [], "tasks": raw.get("tasks"),
            "source": raw.get("source") or "mod", "model": str(raw.get("model") or "")}


def context_view(given: dict, model: str = "", cwd: str = "", env: dict | None = None,
                 settings: list[dict] | None = None) -> dict:
    """The context as mizan shows it: `percent` and `level` are a share of the way to auto-compact when
    the point can be estimated, else of the window, else the share the host reported. env and settings
    default to this process's environment and Claude Code's settings files for cwd."""
    given = given if isinstance(given, dict) else {}
    percent, tokens, window = (_number(given.get(k)) for k in ("percent", "tokens", "window"))
    if percent is None and tokens is None:
        return {"percent": None}
    if tokens is None and window:
        tokens = percent * window / 100   # the mod's share of the window, back to tokens
    if settings is None:
        settings = compaction.read_settings(cwd, dict(os.environ) if env is None else env)
    if env is None:   # Claude Code applies the settings' env blocks; its own environment wins
        env = {**compaction.settings_env(settings), **os.environ}
    found = compaction.estimate(tokens, window, percent, model=model, env=env, settings=settings)
    if tokens is not None and found["compact_at"]:
        shown = tokens / found["compact_at"] * 100
    elif tokens is not None and window:
        shown = tokens / window * 100
    else:
        shown = percent if percent is not None else 0.0
    return {"percent": round(shown), "tokens": tokens, "window": int(window) if window else None,
            "window_percent": round(tokens / window * 100) if tokens is not None and window else None,
            "level": context_level(shown), "levels": list(config.thresholds()), "given_percent": percent,
            **found}


def today() -> str:
    return datetime.date.today().isoformat()


def _network(info: dict) -> tuple[dict, dict]:
    if not info:
        return {}, {}
    if not config.network():
        off = {"state": "off", "why": "off_offline", "tool": ""}
        return off, off
    found = forge.cached(info)
    forge.ensure_fresh(info)
    return found["prs"] or {"state": "loading"}, found["ci"] or {"state": "loading"}


def _dollars(value) -> float:
    """A cost as a sane number: never negative, never NaN or infinite."""
    found = _number(value)
    return found if found is not None and math.isfinite(found) and found > 0 else 0.0


def day_start(before: dict) -> float:
    """What a session had cost when today began: a session open past midnight counts only today's part."""
    if not before:
        return 0.0
    if before.get("date") == today():
        return _dollars(before.get("cost_day_start"))
    return _dollars(before.get("cost_usd"))


def _cost(session: str, usd: float | None, start: float = 0.0) -> dict:
    if usd is None:
        return {"usd": None}
    usd = _dollars(usd)
    others = sum(max(0.0, _dollars(s.get("cost_usd")) - _dollars(s.get("cost_day_start")))
                 for s in status.sessions("mizan")
                 if s.get("date") == today() and s.get("session") != session)
    budget = config.budget()
    found = {"usd": usd, "today_usd": round(others + max(0.0, usd - start), 4), "budget_usd": budget,
             "level": "ok", "day_start": start}
    if budget:
        share = found["today_usd"] / budget
        found["level"] = "bad" if share >= 1 else "warn" if share >= 0.8 else "ok"
    return found


def _tabib(info: dict, ci: dict) -> tuple[dict, bool]:
    """tabib's word on the failed run: the triage mizan's refresh asked for, updated by a diagnosis."""
    if not info or ci.get("state") != "failed" or ci.get("stale"):
        return {}, False
    found = dict(ci.get("tabib") or {})
    runs = status.read("tabib").get("runs") or {}
    mine = (runs.get(info.get("repo", "")) or {}) if isinstance(runs, dict) else {}
    entry = mine.get(info.get("branch", "")) if isinstance(mine, dict) else None
    if isinstance(entry, dict) and entry.get("run") and entry.get("run") == ci.get("run"):
        keys = ("run", "kind", "detail", "confidence", "cause_found", "cause")
        found.update({k: entry.get(k) for k in keys})
    return found, family.find_plugin("tabib") is not None


def _lawha(info: dict) -> tuple[dict, bool]:
    """lawha's latest check of this project's pages; Fix is offered when it failed at this commit."""
    found = family.lawha_check(info.get("repo", "")) if info else {}
    if not found:
        return {}, False
    counts = found.get("counts") if isinstance(found.get("counts"), dict) else {}
    commit = str(found.get("commit") or "")
    head = str(info.get("head") or "")
    current = bool(commit) and head.startswith(commit)
    problems = [{"text": render.clean(p.get("message"), 160),
                 "where": ", ".join(render.clean(w, 30) for w in _list(p.get("where"))[:4])}
                for p in _list(found.get("problems"))[:5] if isinstance(p, dict)]
    view = {"verdict": "pass" if found.get("verdict") == "pass" else "fail", "current": current,
            "fail": family._int(counts.get("fail")), "warn": family._int(counts.get("warn")),
            "widths": len(_list(found.get("widths"))),
            "dirs": [str(d) for d in _list(found.get("dirs"))][:2],
            "themes": [str(t) for t in _list(found.get("themes"))][:2],
            "url": render.clean(found.get("url"), 200),
            "report": render.clean(found.get("report"), 300),
            "created": render.clean(found.get("created"), 20),
            "problems": problems}
    return view, view["verdict"] == "fail" and current and family.find_plugin("lawha") is not None


def build(raw: dict, publish: bool = False) -> dict:
    p = normalize(raw)
    cwd = p["cwd"] or os.getcwd()
    session = p["session"] if status.SAFE_ID.match(p["session"] or "") else ""
    before = status.read("mizan", session) if session else {}
    start = day_start(before)
    info = gitinfo.read(cwd)
    if info and forge.detached(info):
        info = {**info, "creator": "", "creator_source": ""}  # no one started a detached HEAD
    prs, ci = _network(info)
    pr = prs.get("branch_pr") if prs.get("state") == "ok" else None
    if pr and pr.get("author"):
        info = {**info, "creator": pr["author"], "creator_source": "pr"}
    context = context_view(p["context"], p["model"], cwd)
    running = p["agents"]
    if isinstance(p["tasks"], dict):
        items = p["tasks"].get("items")
    else:
        items = tasks.from_transcript(p["transcript"])
        if p["source"] == "statusline":
            # The status line is told nothing about agents: the transcript says which ran and finished.
            called = tasks.agents_from_transcript(p["transcript"])
            running = [a for a in called if a["status"] == "running"]
            items = items or tasks.from_agents(called)
    agents = [{"type": render.clean(a.get("type"), 40),
               "description": render.clean(a.get("description"), 120)}
              for a in running if isinstance(a, dict)][:10]
    lang = i18n.lang()
    snap = {
        "schema": SCHEMA, "version": __version__,
        "created": datetime.datetime.now().isoformat(timespec="seconds"),
        "lang": lang, "session": session, "cwd": cwd, "source": p["source"],
        "git": {k: info.get(k, "") for k in ("repo", "branch", "default", "head", "host", "creator",
                                             "creator_source")} if info else {},
        "prs": prs, "ci": ci, "device": device.read(cwd), "context": context,
        "cost": _cost(session, _number((p["cost"] or {}).get("usd")), start), "agents": agents,
        "tasks": tasks.summarize(items or []), "haris": family.haris_status(session),
    }
    snap["tabib"], snap["why"] = _tabib(info, ci)
    proof = family.proof(info.get("repo", "")) if info else {}
    checks = _list(proof.get("checks"))
    passed = bool(checks) and all(isinstance(c, dict) and c.get("passed") for c in checks)
    snap["proof"] = {"available": bool(proof), "passed": passed, "created": proof.get("created", "")}
    snap["lawha"], snap["fix"] = _lawha(info)
    snap["family"] = family.view(info.get("repo", "") if info else "")
    snap["band"] = render.band(snap, lang)
    snap["detail"] = render.detail(snap, lang)
    snap["alerts"] = [{"key": key, "text": f"{i18n.t(key, lang, p=part['percent'])}: "
                                          f"{i18n.t('d_device_warn', lang, p=device.BAD)}"}
                      for key, part in snap["device"].items() if part.get("level") == "bad"]
    snap["labels"] = render.labels(lang)
    if publish and session:
        found = record(snap, p["transcript"])
        # The status line may publish too; it never hides a mod that published within MOD_FRESH.
        found["mod_at"] = time.time() if found["mod"] else (_number(before.get("mod_at")) or 0.0)
        found["mod"] = time.time() - found["mod_at"] < MOD_FRESH
        found["transcript"] = found["transcript"] or before.get("transcript", "")
        status.publish("mizan", found, session)
    return snap


def record(snap: dict, transcript: str = "") -> dict:
    """What mizan publishes per session (status/mizan/<session>.json): siyaq reads `level`."""
    context = snap["context"]
    return {"session": snap["session"], "cwd": snap["cwd"], "repo": snap["git"].get("repo", ""),
            "branch": snap["git"].get("branch", ""), "level": context.get("level", ""), "context": context,
            "cost_usd": snap["cost"].get("usd"), "cost_day_start": snap["cost"].get("day_start", 0.0),
            "date": today(), "transcript": transcript,
            "device": {k: v.get("percent") for k, v in snap["device"].items()},
            "agents": snap["agents"], "tasks": {"items": snap["tasks"]["items"]},
            "mod": snap["source"] == "mod"}


def latest_payload(cwd: str) -> dict:
    """The newest published session for this folder, as a payload (for report and export)."""
    cwd = os.path.realpath(cwd)
    top = gitinfo.git(cwd, "rev-parse", "--show-toplevel")
    found = [s for s in status.sessions("mizan")
             if os.path.realpath(s.get("cwd") or "") == cwd or (top and s.get("repo") == top)]
    if not found:
        return {"cwd": cwd, "source": "cli"}
    s = max(found, key=lambda s: s.get("updated", 0))
    stored = s.get("context") if isinstance(s.get("context"), dict) else {}
    # the share the host gave, not the one mizan showed: read again, it must mean the same (#471)
    given = {"percent": stored.get("given_percent", stored.get("percent")), "tokens": stored.get("tokens"),
             "window": stored.get("window")}
    return {"session": s.get("session", ""), "cwd": cwd, "context": given,
            "cost": {"usd": s.get("cost_usd")}, "agents": s.get("agents") or [], "tasks": s.get("tasks"),
            "transcript": s.get("transcript", ""), "source": "cli"}
