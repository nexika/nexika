"""Where Claude Code will auto-compact this conversation (#471), so mizan's level is a share of the way there.

Claude Code's rule, from its docs (checked 29 Dec 2026, Claude Code 2.1.358):
- code.claude.com/docs/en/model-config: on current models with a native 1M window the default `auto`
  window "is 400K", and "On `auto` at 400K, compaction runs at about 367K tokens"; after `/autocompact 1M`
  "compaction runs at about 967K tokens". Other models compact at their context limit (200K ones at the
  200K boundary).
- env-vars: CLAUDE_CODE_AUTO_COMPACT_WINDOW sets the window (100000 or more; it beats the settings);
  CLAUDE_AUTOCOMPACT_PCT_OVERRIDE compacts earlier within the window and, on native 1M models, "makes the
  default window 1M"; DISABLE_AUTO_COMPACT and DISABLE_COMPACT turn compaction off.
- settings-reference: autoCompactWindow (and per model in modelSettings, which /autocompact writes),
  autoCompactEnabled, idleCompaction; idle compaction runs about an hour after the last request once the
  context reaches CLAUDE_CODE_IDLE_COMPACT_MIN_TOKENS (default 200,000, never below 100,000).
- statusline: since v2.1.336 `used_percentage` is a share of the auto-compact window.
Inferred, not documented: the point sits BUFFER tokens under the window (400K -> ~367K, 1M -> ~967K), and
the same gap holds for other windows.

Plain values in, plain values out: `estimate` reads nothing, `read_settings` only reads files.
"""
from __future__ import annotations

import json
import os
import re

NATIVE_1M = 1_000_000      # a window this size is a native 1M model ...
AUTO_WINDOW_1M = 400_000   # ... whose default `auto` window is 400K (documented)
BUFFER = 33_000            # window minus the point: 400K -> 367K, 1M -> 967K (inferred from those two)
MIN_WINDOW = 100_000       # a smaller CLAUDE_CODE_AUTO_COMPACT_WINDOW is treated as 100K (documented)
IDLE_MIN = 200_000         # idle compaction applies from this many tokens (documented default)
IDLE_FLOOR = 100_000       # and never below this (documented)
REPORTED_BELOW = 0.97      # a reported share implies a window this much smaller than the model's: it is real
MIN_REPORTED_TOKENS = 20_000  # below this a rounded percentage says too little about the window
MANAGED = "/etc/claude-code/managed-settings.json"
_SIZE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*([km]?)\s*$", re.IGNORECASE)
_TRUE = {"1", "true", "yes", "on"}


def parse_size(value) -> int | None:
    """A token count as Claude Code takes it: 400000, "400000", "400k", "1M". None for anything else."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return int(value) if value > 0 else None
    found = _SIZE.match(value) if isinstance(value, str) else None
    if not found:
        return None
    size = float(found.group(1)) * {"": 1, "k": 1_000, "m": 1_000_000}[found.group(2).lower()]
    return int(size) if size > 0 else None


def _saved_window(settings: list[dict], model: str) -> int | None:
    """The first settings file (highest first) that sets a window: its entry for the model beats its
    top-level key. Without a model, saved per-model windows count only when they all agree."""
    for data in settings:
        per_model = data.get("modelSettings") if isinstance(data.get("modelSettings"), dict) else {}
        entries = [v for v in per_model.values() if isinstance(v, dict) and "autoCompactWindow" in v]
        if model and isinstance(per_model.get(model), dict) and "autoCompactWindow" in per_model[model]:
            size = parse_size(per_model[model]["autoCompactWindow"])
        elif not model and entries and len({parse_size(v["autoCompactWindow"]) for v in entries}) == 1:
            size = parse_size(entries[0]["autoCompactWindow"])
        else:
            size = parse_size(data.get("autoCompactWindow"))
        if size:
            return size
    return None


def _reported_window(tokens: float | None, window: int, percent: float | None) -> int | None:
    """The auto-compact window that Claude Code's own share implies, when it is one (the status line,
    v2.1.336 and later)."""
    if not tokens or tokens < MIN_REPORTED_TOKENS or not percent or percent <= 0:
        return None
    implied = tokens * 100 / percent
    return int(round(implied, -3)) if implied <= window * REPORTED_BELOW else None


def _turned_off(env: dict, settings: list[dict]) -> bool:
    if any(str(env.get(k, "")).strip().lower() in _TRUE for k in ("DISABLE_AUTO_COMPACT", "DISABLE_COMPACT")):
        return True
    return next((d["autoCompactEnabled"] is False for d in settings if "autoCompactEnabled" in d), False)


def _idle_at(env: dict, settings: list[dict], compact_at: int) -> int | None:
    if next((d["idleCompaction"] is False for d in settings if "idleCompaction" in d), False):
        return None
    raw = str(env.get("CLAUDE_CODE_IDLE_COMPACT_MIN_TOKENS", "")).strip()
    found = max(IDLE_FLOOR, int(raw)) if raw.isdigit() and int(raw) > 0 else IDLE_MIN
    return found if found < compact_at else None


def estimate(tokens: float | None, window: float | None, percent: float | None = None, *, model: str = "",
             env: dict | None = None, settings: list[dict] | None = None) -> dict:
    """Where this conversation auto-compacts. `percent` is the share the host reported, `env` and
    `settings` (Claude Code's settings files, highest first) what moves the point.

    Returns compact_at (tokens, or None when it can't be known or compaction is off), source (reported,
    env, setting, auto, window, off, unknown), window_size (the auto-compact window) and idle_at (where
    idle compaction applies, or None)."""
    env, settings = env or {}, [s for s in (settings or []) if isinstance(s, dict)]
    window = int(window) if window and window > 0 else None
    if _turned_off(env, settings):
        return {"compact_at": None, "source": "off", "window_size": None, "idle_at": None}
    if not window:
        return {"compact_at": None, "source": "unknown", "window_size": None, "idle_at": None}
    reported = _reported_window(tokens, window, percent)
    from_env = parse_size(env.get("CLAUDE_CODE_AUTO_COMPACT_WINDOW"))
    saved = _saved_window(settings, model)
    pct = parse_size(env.get("CLAUDE_AUTOCOMPACT_PCT_OVERRIDE"))
    pct = pct if pct and pct <= 100 else None
    if reported:
        size, source = reported, "reported"
    elif from_env:
        size, source = max(MIN_WINDOW, from_env), "env"
    elif saved:
        size, source = max(MIN_WINDOW, saved), "setting"
    elif window >= NATIVE_1M:
        size, source = (window if pct else AUTO_WINDOW_1M), "auto"
    else:
        size, source = window, "window"
    size = min(size, window)
    compact_at = size - BUFFER
    if pct and not reported:
        compact_at = min(compact_at, size * pct // 100)
    return {"compact_at": compact_at, "source": source, "window_size": size,
            "idle_at": _idle_at(env, settings, compact_at)}


def _read_json(path: str) -> dict | None:
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def settings_env(settings: list[dict]) -> dict:
    """The variables the settings files' `env` blocks set; a higher file (earlier in the list) wins."""
    found: dict = {}
    for data in reversed(settings):
        block = data.get("env")
        if isinstance(block, dict):
            found.update({str(k): str(v) for k, v in block.items()})
    return found


def read_settings(cwd: str, env: dict, managed: str | None = None) -> list[dict]:
    """Claude Code's settings files that exist, highest first: managed, the project's local and shared
    files, then the user's (CLAUDE_CONFIG_DIR moves ~/.claude). A missing or broken file is skipped."""
    home = env.get("CLAUDE_CONFIG_DIR") or os.path.expanduser("~/.claude")
    paths = [managed or MANAGED]
    if cwd:
        paths += [os.path.join(cwd, ".claude", name) for name in ("settings.local.json", "settings.json")]
    paths.append(os.path.join(home, "settings.json"))
    return [data for data in map(_read_json, paths) if data is not None]
