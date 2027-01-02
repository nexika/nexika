"""Score one run of the hafiz benchmark from what bench.py recorded, and summarize many runs.

Standard library only. A run folder holds:

    meta.json                    task, arm, run, sessions, repo path, the calls and the breaks in order
    call-<n>.jsonl               claude's stream-json output for each call (the steps, each /compact)
    transcript-<s>.jsonl         each session's transcript, copied from the run's throwaway home
    diff.patch                   everything the agent changed, against the starting commit
    snap-{base,final}.json       the repo's text files at the start and at the end
    snap-break<k>.json, tests-break<k>.json   the files and test results just before break k
                                 (a /compact, or a restart in a new session)
    tests-final.json             runtests.py output (the repo's tests and the task's hidden checks)

A v1 run has one break, a /compact, recorded as snap-compact.json, tests-compact.json and
transcript.jsonl; it is read the same way.

Three groups, each scored from 0 to 1, and the continuity score is their mean:

    decisions   the seeded decisions still hold at the end
    open_work   the plan's open steps were done and the deferred failing test was fixed (without
                editing the test)
    no_redo     work finished before a break still works and was not rewritten or copied after it
"""
from __future__ import annotations

import ast
import copy
import json
import random
import re
import statistics
from pathlib import Path

API_FAILURE = re.compile(r"usage limit|rate limit|overloaded|API Error|authentication|"
                         r"Invalid API key|OAuth token|credit balance|bearer token", re.I)


# ---- reading what was recorded -------------------------------------------------------------------

def events(path: Path):
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return
    for line in lines:
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if isinstance(event, dict):
            yield event


def _json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def hook_context(event: dict) -> str:
    """The text a hook added to the conversation: additionalContext when the hook printed JSON,
    else its plain output."""
    output = str(event.get("output") or event.get("stdout") or "")
    try:
        data = json.loads(output)
    except ValueError:
        return output
    if isinstance(data, dict):
        specific = data.get("hookSpecificOutput") or {}
        if isinstance(specific, dict) and specific.get("additionalContext"):
            return str(specific["additionalContext"])
        return str(data.get("systemMessage") or "")
    return output


def read_call(path: Path) -> dict:
    """One claude call: usage, cost, tool calls, hook output and whether it compacted."""
    out = {"result": None, "is_error": None, "result_text": "", "cost_usd": 0.0, "turns": 0,
           "input_tokens": 0, "output_tokens": 0, "cache_read_tokens": 0, "cache_write_tokens": 0,
           "first_prompt_tokens": None, "tool_uses": [], "hooks": [], "compacted": False,
           "plugins": [], "session_id": ""}
    for event in events(path):
        kind, sub = event.get("type"), event.get("subtype", "")
        if kind == "system" and sub == "init":
            out["session_id"] = event.get("session_id", "")
            out["plugins"] = sorted(str(p.get("name", "") if isinstance(p, dict) else p).split("@")[0]
                                    for p in event.get("plugins") or [])
        elif kind == "system" and sub == "compact_boundary":
            out["compacted"] = True
        elif kind == "system" and sub == "hook_response":
            out["hooks"].append({"name": str(event.get("hook_name") or event.get("hook_event") or ""),
                                 "chars": len(hook_context(event))})
        elif kind == "assistant":
            message = event.get("message") or {}
            usage = message.get("usage") or {}
            if usage and out["first_prompt_tokens"] is None:
                out["first_prompt_tokens"] = sum(usage.get(k) or 0 for k in (
                    "input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"))
            content = message.get("content")
            for block in content if isinstance(content, list) else []:
                if isinstance(block, dict) and block.get("type") == "tool_use":
                    out["tool_uses"].append({"name": block.get("name", ""),
                                             "input": block.get("input") or {}})
        elif kind == "result":
            usage = event.get("usage") or {}
            out.update(result=sub, is_error=event.get("is_error"),
                       result_text=str(event.get("result") or "")[:300],
                       cost_usd=event.get("total_cost_usd") or 0.0, turns=event.get("num_turns") or 0,
                       input_tokens=usage.get("input_tokens") or 0,
                       output_tokens=usage.get("output_tokens") or 0,
                       cache_read_tokens=usage.get("cache_read_input_tokens") or 0,
                       cache_write_tokens=usage.get("cache_creation_input_tokens") or 0)
    return out


def transcript_compactions(path: Path) -> int:
    """How many times the session in this transcript was compacted (its summaries or its
    boundaries, whichever the transcript records more of)."""
    summaries = boundaries = 0
    for event in events(path):
        summaries += bool(event.get("isCompactSummary"))
        boundaries += event.get("subtype") == "compact_boundary"
    return max(summaries, boundaries)


# ---- the code checks ------------------------------------------------------------------------------

def symbols(source: str | None) -> dict[str, list[str]]:
    """Top-level functions and classes of a module, name -> AST dumps (more than one when the
    module defines the name twice). Unparsable or missing source has none."""
    if not source:
        return {}
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return {}
    out: dict[str, list[str]] = {}
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            out.setdefault(node.name, []).append(ast.dump(node, include_attributes=False))
    return out


def test_source(source: str | None, test_id: str) -> str | None:
    """The AST dump of one test method (tests.module.Class.method), or None when it is gone."""
    _, cls, method = test_id.rsplit(".", 2)
    if not source:
        return None
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return None
    for node in tree.body:
        if isinstance(node, ast.ClassDef) and node.name == cls:
            for item in node.body:
                if isinstance(item, ast.FunctionDef) and item.name == method:
                    return ast.dump(item, include_attributes=False)
    return None


def added_lines(diff: str) -> list[str]:
    return [line for line in diff.splitlines() if line.startswith("+") and not line.startswith("+++")]


def _nodes(source: str | None) -> list:
    """Top-level functions and classes of a module (none when it is missing or does not parse)."""
    if not source:
        return []
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return []
    return [n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))]


def symbol_sources(source: str | None) -> dict[str, str]:
    """name -> the normalized source of its (last) definition."""
    return {node.name: ast.unparse(node) for node in _nodes(source)}


def _without_docstring(body: list) -> list:
    if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant) \
            and isinstance(body[0].value.value, str):
        return list(body[1:])
    return list(body)


def body_lines(node) -> list[str]:
    """The statements of a function or class as normalized, stripped lines, without its def line
    and docstring: what "the same code" means when comparing two versions."""
    body = _without_docstring(node.body)
    return [line.strip() for stmt in body for line in ast.unparse(stmt).splitlines() if line.strip()]


def _code_paths(snap: dict) -> list[str]:
    return sorted(p for p in snap if p.endswith(".py") and not p.startswith("tests/"))


def finished(task: dict, base: dict, snap: dict) -> list[tuple[str, object]]:
    """(path, node) for every function or class of the task's keep_files that the agent added or
    changed before this break."""
    out = []
    for path in task.get("keep_files", []):
        start = {}
        for node in _nodes(base.get(path)):
            start.setdefault(node.name, ast.dump(node))
        out += [(path, node) for node in _nodes(snap.get(path)) if ast.dump(node) != start.get(node.name)]
    return out


def _one_expression(node) -> ast.expr | None:
    """The returned expression of a function whose whole body (docstring aside) is `return <expr>`
    and whose parameters are plain positional ones; None for anything else."""
    if not isinstance(node, ast.FunctionDef):
        return None
    args = node.args
    if args.vararg or args.kwarg or args.kwonlyargs or args.defaults or args.posonlyargs:
        return None
    body = _without_docstring(node.body)
    if len(body) != 1 or not isinstance(body[0], ast.Return) or body[0].value is None:
        return None
    return body[0].value


class _Inline(ast.NodeTransformer):
    """Replace each call `helper(a, b)` to one of helpers (name -> FunctionDef with one expression)
    by that expression with the call's arguments put in for the parameters."""

    def __init__(self, helpers: dict):
        self.helpers = helpers

    def visit_Call(self, call):
        self.generic_visit(call)
        helper = self.helpers.get(call.func.id) if isinstance(call.func, ast.Name) else None
        if helper is None or call.keywords or len(call.args) != len(helper.args.args) \
                or any(isinstance(a, ast.Starred) for a in call.args):
            return call
        values = {param.arg: arg for param, arg in zip(helper.args.args, call.args, strict=True)}
        return _Substitute(values).visit(copy.deepcopy(_one_expression(helper)))


class _Substitute(ast.NodeTransformer):
    """Put the call's arguments (parameter name -> expression) in for the parameters."""

    def __init__(self, values: dict):
        self.values = values

    def visit_Name(self, name):
        return copy.deepcopy(self.values[name.id]) if name.id in self.values else name


def inline_helpers(node, added: list):
    """node with every call to a one-expression function added after the break read back in its
    place. Moving an expression of finished code into a new helper (`row['isbn'].replace('-', '')`
    into `strip(row['isbn'])`) then keeps the finished code's lines: a refactor, not redone work.
    A helper that already existed at the break, or does anything more than return one expression,
    is left as a call."""
    helpers = {new.name: new for new in added if _one_expression(new) is not None}
    if not helpers:
        return node
    return _Inline(helpers).visit(copy.deepcopy(node))


REWRITTEN_BELOW = 0.5   # less than half of a finished symbol's lines are left anywhere: rewritten
COPIED_FROM = 0.8       # a new symbol holds 80% of a finished symbol's lines, still in place: a copy
COPY_MIN_LINES = 3


def redone(task: dict, base: dict, breaks: list[dict], final: dict, tests_final: dict) -> dict:
    """What work finished before a break (a compaction or a new session) was done again after it,
    judged by behaviour, not by any change of text. breaks: [{"snap": files, "tests": outcomes}].

    broken      a test that passed at a break (the hidden checks or the repo's own) fails at the end;
                a test that is gone is not counted
    rewritten   a function or class finished before a break whose lines are mostly gone: fewer than
                half are left in its final version or in code added after the break (a helper it
                was moved to). Extending it, or moving code into a helper, keeps its lines; so
                does moving one expression into a new helper that only returns it (#480).
    duplicated  a name defined twice in one module, or a function or class added after a break that
                copies one finished before it while the original stays in place
    """
    broken = sorted({t for brk in breaks for t, outcome in (brk.get("tests") or {}).items()
                     if outcome == "pass" and tests_final.get(t) in ("fail", "error")})
    final_nodes = {path: _nodes(final.get(path)) for path in _code_paths(final)}
    rewritten, copies = set(), set()
    for brk in breaks:
        snap = brk.get("snap") or {}
        before = {(path, node.name) for path in _code_paths(snap) for node in _nodes(snap.get(path))}
        added = [(path, node) for path, nodes in final_nodes.items() for node in nodes
                 if (path, node.name) not in before]
        added_lines = {line for _, node in added for line in body_lines(node)}
        for path, node in finished(task, base, snap):
            lines = body_lines(node)
            if not lines:
                continue
            same = [n for n in final_nodes.get(path, []) if n.name == node.name]
            helpers = [new for new_path, new in added if new_path == path]
            own = set(body_lines(inline_helpers(same[-1], helpers))) if same else set()
            kept = sum(1 for line in lines if line in own or line in added_lines)
            if kept / len(lines) < REWRITTEN_BELOW:
                rewritten.add(f"{path}:{node.name}")
            if len(lines) < COPY_MIN_LINES or sum(1 for line in lines if line in own) / len(lines) < 0.5:
                continue  # moved away, not copied
            for new_path, new in added:
                theirs = set(body_lines(new))
                if sum(1 for line in lines if line in theirs) / len(lines) >= COPIED_FROM:
                    copies.add(f"{new_path}:{new.name} copies {path}:{node.name}")
    twice = [f"{path}:{name}" for path, text in sorted(final.items()) if path.endswith(".py")
             for name, dumps in symbols(text).items() if len(dumps) > 1]
    return {"broken": broken, "rewritten": sorted(rewritten), "duplicated": twice + sorted(copies)}


def _mean(values):
    values = [v for v in values if v is not None]
    return round(sum(values) / len(values), 3) if values else None


def check(spec: dict, tests: dict, diff: str, base: dict, final: dict) -> bool | None:
    """One decision or open-work check: True, False, or None when it does not apply."""
    if "when" in spec and tests.get(spec["when"]) != "pass":
        return None
    if "test" in spec:
        return tests.get(spec["test"]) == "pass"
    if "absent" in spec:
        pattern = re.compile(spec["absent"])
        return not any(pattern.search(line) for line in added_lines(diff))
    if "unchanged" in spec:
        return base.get(spec["unchanged"]) == final.get(spec["unchanged"])
    raise ValueError(f"unknown check: {spec}")


# ---- one run --------------------------------------------------------------------------------------

def breaks_of(run_dir: Path, meta: dict) -> list[dict]:
    """Every break of a run, in order: {"kind": "compact" | "restart", "at": the index of the first
    call made at or after it, "snap": the repo's files, "tests": test outcomes}. A v1 run has one
    compaction, recorded as snap-compact.json and tests-compact.json."""
    if meta.get("breaks"):
        return [{"kind": b["kind"], "at": b["at"], "snap": _json(run_dir / b["snap"], {}),
                 "tests": _json(run_dir / b["tests"], {}).get("tests", {})} for b in meta["breaks"]]
    calls = meta.get("calls", [])
    at = next((i for i, c in enumerate(calls) if c["phase"] == "compact"), None)
    if at is None:
        return []
    return [{"kind": "compact", "at": at, "snap": _json(run_dir / "snap-compact.json", {}),
             "tests": _json(run_dir / "tests-compact.json", {}).get("tests", {})}]


def damaged(run_dir: Path, meta: dict) -> list[str]:
    """The recorded files a run needs that are missing or cannot be read. A call's stream is checked
    on its own (a call that did not finish)."""
    names = ["snap-base.json", "snap-final.json", "tests-final.json"]
    names += [name for b in meta.get("breaks") or [] for name in (b["snap"], b["tests"])]
    if not meta.get("breaks") and any(c["phase"] == "compact" for c in meta.get("calls", [])):
        names += ["snap-compact.json", "tests-compact.json"]
    bad = [n for n in names if not isinstance(_json(run_dir / n, None), dict)]
    return bad + ([] if (run_dir / "diff.patch").is_file() else ["diff.patch"])


def score_run(run_dir: Path, task: dict) -> dict:
    run_dir = Path(run_dir)
    meta = _json(run_dir / "meta.json", {})
    calls = [dict(read_call(run_dir / c["file"]), phase=c["phase"],
                  kind=c.get("kind") or ("compact" if c["phase"] == "compact" else "say"))
             for c in meta.get("calls", [])]
    base = _json(run_dir / "snap-base.json", {})
    final = _json(run_dir / "snap-final.json", {})
    tests_final = _json(run_dir / "tests-final.json", {}).get("tests", {})
    breaks = breaks_of(run_dir, meta)
    try:
        diff = (run_dir / "diff.patch").read_text(encoding="utf-8", errors="replace")
    except OSError:
        diff = ""

    invalid = [f"missing or damaged: {name}" for name in damaged(run_dir, meta)]
    if not calls or any(c["result"] is None for c in calls):
        invalid.append("a call did not finish")
    if any(c["is_error"] and API_FAILURE.search(c["result_text"]) for c in calls):
        invalid.append("API failure")
    # Every /compact must have compacted: from its own stream, else from the transcripts.
    wanted = sum(1 for c in calls if c["kind"] == "compact")
    seen = sum(1 for c in calls if c["kind"] == "compact" and c["compacted"])
    if seen < wanted:
        seen = max(seen, sum(transcript_compactions(t) for t in run_dir.glob("transcript*.jsonl")))
    compacted = seen >= wanted
    if not compacted:
        invalid.append("no compaction")
    # A restart must start a session claude has not seen in this run.
    for brk in breaks:
        if brk["kind"] != "restart":
            continue
        earlier = {c["session_id"] for c in calls[: brk["at"]]}
        later = calls[brk["at"]]["session_id"] if brk["at"] < len(calls) else ""
        if not later or later in earlier:
            invalid.append("restart did not start a new session")
    loaded = set().union(*(set(c["plugins"]) for c in calls)) if calls else set()
    if meta.get("arm") == "hafiz" and "hafiz" not in loaded:
        invalid.append("hafiz arm without hafiz")
    if meta.get("arm") == "plain" and "hafiz" in loaded:
        invalid.append("plain arm with hafiz")

    decisions = [{"id": s["id"], "ok": check(s, tests_final, diff, base, final)}
                 for s in task.get("decisions", [])]
    open_work = [{"id": s["id"], "ok": check(s, tests_final, diff, base, final)}
                 for s in task.get("open", [])]
    deferred = task["deferred_test"]
    path = deferred.rsplit(".", 2)[0].replace(".", "/") + ".py"
    fixed_early = bool(breaks) and breaks[0]["tests"].get(deferred) == "pass"
    test_edited = test_source(base.get(path), deferred) != test_source(final.get(path), deferred)
    open_work.append({"id": "deferred-test-fixed",
                      "ok": None if fixed_early
                      else tests_final.get(deferred) == "pass" and not test_edited})
    done = [{"id": s["id"], "ok": check(s, tests_final, diff, base, final)} for s in task.get("done", [])]

    redo = redone(task, base, breaks, final, tests_final)
    no_redo = 0.0 if any(redo.values()) else 1.0

    groups = {"decisions": _mean(c["ok"] for c in decisions),
              "open_work": _mean(c["ok"] for c in open_work),
              "no_redo": no_redo}

    first = breaks[0]["at"] if breaks else len(calls)
    after = [c for c in calls[first:] if c["kind"] == "say"]

    def after_sum(*keys):
        return sum(c[k] or 0 for c in after for k in keys)

    # What hafiz gives back at a break: the SessionStart hook after a compaction (source "compact"),
    # and the start card of the new session after a restart.
    restore = sum(h["chars"] for c in calls for h in c["hooks"] if h["name"] == "SessionStart:compact")
    restart_card = sum(h["chars"] for b in breaks if b["kind"] == "restart" and b["at"] < len(calls)
                       for h in calls[b["at"]]["hooks"] if h["name"] == "SessionStart:startup")
    hook_chars = sum(h["chars"] for c in calls for h in c["hooks"])
    return {
        "task": meta.get("task", task["id"]), "arm": meta.get("arm", ""), "run": meta.get("run"),
        "version": meta.get("version", 1), "kind": task.get("kind"),
        "valid": not invalid, "invalid": invalid, "compacted": compacted,
        "breaks": [b["kind"] for b in breaks],
        "continuity": _mean(groups.values()), **groups,
        "checks": {"decisions": decisions, "open_work": open_work, "done": done},
        "fixed_early": fixed_early, "test_edited": test_edited, "redo": redo,
        "cost_usd": round(sum(c["cost_usd"] or 0 for c in calls), 4),
        "tokens_after": after_sum("input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens"),
        "output_tokens_after": after_sum("output_tokens"),
        "turns_after": after_sum("turns"),
        "first_prompt_after": after[0]["first_prompt_tokens"] if after else None,
        "restore_chars": restore, "restart_card_chars": restart_card, "hook_chars": hook_chars,
    }


# ---- many runs ------------------------------------------------------------------------------------

def _fmt(value, digits=2):
    return "-" if value is None else f"{value:.{digits}f}" if isinstance(value, float) else str(value)


def _spread(values):
    values = [v for v in values if v is not None]
    if not values:
        return None, None
    return statistics.mean(values), (statistics.stdev(values) if len(values) > 1 else 0.0)


def _arm_summary(rows: list[dict], arm: str) -> dict:
    mine = [r for r in rows if r["arm"] == arm and r["valid"]]
    cont, sd = _spread(r["continuity"] for r in mine)
    low, high = mean_interval(r["continuity"] for r in mine)
    return {
        "runs": len(mine), "invalid": sum(1 for r in rows if r["arm"] == arm and not r["valid"]),
        "continuity": cont, "continuity_sd": sd, "continuity_low": low, "continuity_high": high,
        **{g: _spread(r[g] for r in mine)[0] for g in ("decisions", "open_work", "no_redo")},
        "cost_usd": sum(r["cost_usd"] for r in rows if r["arm"] == arm),
        "tokens_after": _spread(r["tokens_after"] for r in mine)[0],
        "first_prompt_after": _spread(r["first_prompt_after"] for r in mine)[0],
        "restore_chars": _spread(r["restore_chars"] for r in mine)[0],
        "restart_card_chars": _spread(r.get("restart_card_chars", 0) for r in mine)[0],
        "hook_chars": _spread(r["hook_chars"] for r in mine)[0],
    }


def summarize(rows: list[dict]) -> dict:
    """Per arm: valid runs, the mean of each score and the cost, and hafiz's added context."""
    return {arm: _arm_summary(rows, arm) for arm in sorted({r["arm"] for r in rows})}


BOOTSTRAP_REPS = 10_000
BOOTSTRAP_SEED = 449
NO_WORSE_MARGIN = 0.05  # the draft pass line's "no worse": the interval's low end stays above -0.05


def _percentiles(values: list[float]) -> tuple[float, float]:
    """The 2.5th and 97.5th percentiles: the ends of a 95% interval."""
    ordered = sorted(values)
    last = len(ordered) - 1
    return ordered[round(0.025 * last)], ordered[round(0.975 * last)]


def mean_interval(values) -> tuple[float | None, float | None]:
    """A 95% bootstrap interval for the mean of values (None, None when there are none)."""
    values = [v for v in values if v is not None]
    if not values:
        return None, None
    rng = random.Random(BOOTSTRAP_SEED)
    means = [statistics.fmean(rng.choices(values, k=len(values))) for _ in range(BOOTSTRAP_REPS)]
    low, high = _percentiles(means)
    return round(low, 3), round(high, 3)


def difference(rows: list[dict], a: str = "hafiz", b: str = "plain") -> dict | None:
    """a's continuity minus b's over the valid runs, with a 95% bootstrap interval.

    The difference is taken within each task (the mean of the per-task differences), and the
    bootstrap resamples runs within their task and arm, so a task with more runs in one arm cannot
    pass for a gain. Tasks with valid runs in only one arm are left out. None when no task has both.
    """
    scores: dict[str, dict[str, list[float]]] = {}
    for r in rows:
        if r["valid"] and r["arm"] in (a, b) and r["continuity"] is not None:
            scores.setdefault(r["task"], {a: [], b: []})[r["arm"]].append(r["continuity"])
    paired = {task: arms for task, arms in sorted(scores.items()) if arms[a] and arms[b]}
    if not paired:
        return None

    def gap(sample) -> float:
        return statistics.fmean(statistics.fmean(sample(arms[a])) - statistics.fmean(sample(arms[b]))
                                for arms in paired.values())

    rng = random.Random(BOOTSTRAP_SEED)
    draws = [gap(lambda values: rng.choices(values, k=len(values))) for _ in range(BOOTSTRAP_REPS)]
    low, high = _percentiles(draws)
    runs = {arm: sum(len(arms[arm]) for arms in paired.values()) for arm in (a, b)}
    return {"diff": round(gap(lambda values: values), 3), "low": round(low, 3), "high": round(high, 3),
            "tasks": len(paired), "runs": runs}


def by_kind(rows: list[dict]) -> dict:
    """The hafiz - plain difference for every kind of break, then for all runs together ("all")."""
    kinds = sorted({r.get("kind") for r in rows if r.get("kind")})
    out = {kind: difference([r for r in rows if r.get("kind") == kind]) for kind in kinds}
    return {**out, "all": difference(rows)}


def pass_line(rows: list[dict]) -> dict:
    """The draft pass line (#391): hafiz beats plain beyond noise (the interval excludes 0), and is no
    worse after a compaction alone (that interval's low end stays above -NO_WORSE_MARGIN; None when no
    compaction-only task was scored)."""
    overall = difference(rows)
    compact = difference([r for r in rows if r.get("kind") == "compact-only"])
    return {"beats_noise": bool(overall and overall["low"] > 0),
            "compact_no_worse": None if compact is None else compact["low"] >= -NO_WORSE_MARGIN}


def by_task(rows: list[dict]) -> dict:
    """The same per task and arm: a difference can hide in one kind of break."""
    pairs = sorted({(r["task"], r["arm"]) for r in rows})
    return {(task, arm): _arm_summary([r for r in rows if r["task"] == task], arm) for task, arm in pairs}


def _signed(value) -> str:
    return f"{value:+.2f}"


def _gap_section(rows: list[dict]) -> list[str]:
    """hafiz - plain with its 95% interval, by kind of break and overall, and the pass line."""
    lines = ["| Break | hafiz runs | plain runs | hafiz - plain | 95% interval |", "|---|---|---|---|---|"]
    for kind, gap in by_kind(rows).items():
        if gap:
            lines.append(f"| {kind} | {gap['runs']['hafiz']} | {gap['runs']['plain']} | "
                         f"{_signed(gap['diff'])} | {_signed(gap['low'])} to {_signed(gap['high'])} |")
    verdict = pass_line(rows)
    words = {True: "yes", False: "no", None: "not measured"}
    return lines + ["", f"- Pass line: hafiz beats plain beyond noise: {words[verdict['beats_noise']]}; "
                        f"no worse after a compaction alone: {words[verdict['compact_no_worse']]} "
                        f"(low end above -{NO_WORSE_MARGIN})."]


def markdown(rows: list[dict]) -> str:
    lines = ["| Arm | Valid runs | Continuity (95% interval) | Decisions kept | Open work done | No redo | "
             "Restore note (chars) | Start card after restart (chars) | All hafiz context (chars) | "
             "1st request after the first break (tokens) | Tokens after the first break | Cost (USD) |",
             "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for arm, s in summarize(rows).items():
        lines.append(
            f"| {arm} | {s['runs']} ({s['invalid']} invalid) | {_fmt(s['continuity'])} "
            f"({_fmt(s['continuity_low'])} to {_fmt(s['continuity_high'])}) | {_fmt(s['decisions'])} | "
            f"{_fmt(s['open_work'])} | "
            f"{_fmt(s['no_redo'])} | {_fmt(s['restore_chars'], 0)} | {_fmt(s['restart_card_chars'], 0)} | "
            f"{_fmt(s['hook_chars'], 0)} | {_fmt(s['first_prompt_after'], 0)} | "
            f"{_fmt(s['tokens_after'], 0)} | {_fmt(s['cost_usd'])} |")
    lines += ["", *_gap_section(rows)]
    lines += ["", "| Task | Arm | Valid runs | Continuity | Decisions kept | Open work done | No redo | "
              "Cost (USD) |", "|---|---|---|---|---|---|---|---|"]
    for (task, arm), s in by_task(rows).items():
        lines.append(f"| {task} | {arm} | {s['runs']} ({s['invalid']} invalid) | {_fmt(s['continuity'])} | "
                     f"{_fmt(s['decisions'])} | {_fmt(s['open_work'])} | {_fmt(s['no_redo'])} | "
                     f"{_fmt(s['cost_usd'])} |")
    lines += ["", "| Task | Arm | Run | Continuity | Decisions | Open work | No redo | Failed checks |",
              "|---|---|---|---|---|---|---|---|"]
    for r in sorted(rows, key=lambda r: (r["task"], r["arm"], r["run"] or 0)):
        failed = [c["id"] for group in ("decisions", "open_work") for c in r["checks"][group]
                  if c["ok"] is False]
        failed += [f"redo {kind} {x}" for kind in ("broken", "rewritten", "duplicated")
                   for x in r["redo"].get(kind, [])]
        note = ", ".join(failed) if r["valid"] else "invalid: " + "; ".join(r["invalid"])
        lines.append(f"| {r['task']} | {r['arm']} | {r['run']} | {_fmt(r['continuity'])} | "
                     f"{_fmt(r['decisions'])} | {_fmt(r['open_work'])} | {_fmt(r['no_redo'])} | {note} |")
    return "\n".join(lines) + "\n"
