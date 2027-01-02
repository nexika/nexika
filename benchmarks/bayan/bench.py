#!/usr/bin/env python3
"""bayan's blind reader test (#461): do people find the answers clearer with bayan than without it?

Each prompt in prompts.tsv is a real question someone else wrote. Claude Code answers it twice, in an
empty folder with no tools: once with no plugins ("plain") and once with only bayan ("bayan", reader
level developer). People who didn't build Nexika then see each pair blind and pick the clearer answer.

    python3 benchmarks/bayan/bench.py gen --model sonnet --budget 2.5   # the answers (paid model calls)
    python3 benchmarks/bayan/bench.py pairs                             # key.json, pairs.json, judge.html
    python3 benchmarks/bayan/bench.py score votes.json [codes.txt]      # the report as Markdown

Runs and the key live in ~/nexika-bench/bayan (--out moves it), outside the repo, until judging ends:
a judge who could read the key wouldn't be blind.
"""
from __future__ import annotations

import argparse
import base64
import contextlib
import json
import math
import os
import random
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
PROMPTS = HERE / "prompts.tsv"
PAGE = HERE / "judge.html"
DEFAULT_OUT = Path.home() / "nexika-bench" / "bayan"
PAID_LOCK = Path.home() / "nexika-bench" / ".paid.lock"
ARMS = ("plain", "bayan")
LANGS = ("en", "ar")
PER_LANG = 10  # prompts in each language
FIELDS = ("id", "lang", "url", "source", "license", "author", "topic", "text")
SEED = 461
RUN_TIMEOUT = 300
PASS_RATE, PASS_VOTES = 0.6, 30  # #391: preferred in at least 60% of at least 30 blind votes
CODE_PREFIX = "BAYAN1:"


def say(msg: str) -> None:
    print(msg, file=sys.stderr, flush=True)


# ---------------------------------------------------------------- prompts


def load_prompts(path: Path = PROMPTS) -> list[dict]:
    """The prompts with their source. A row that can't be used stops the run: a pair judged on a
    broken prompt can't be taken back once people have voted."""
    out, seen = [], set()
    lines = path.read_text(encoding="utf-8").splitlines()
    for n, line in enumerate(lines, 1):
        if not line.strip() or line.startswith("#") or line.startswith("id\t"):
            continue
        cells = line.split("\t")
        if len(cells) != len(FIELDS):
            raise SystemExit(f"{path.name}:{n}: {len(cells)} columns, expected {len(FIELDS)}")
        row = dict(zip(FIELDS, cells, strict=True))
        row["text"] = row["text"].replace("\\n", "\n").strip()
        if row["id"] in seen:
            raise SystemExit(f"{path.name}:{n}: {row['id']} is there twice")
        if row["lang"] not in LANGS:
            raise SystemExit(f"{path.name}:{n}: language {row['lang']!r}, expected one of {LANGS}")
        if not row["url"].startswith("https://"):
            raise SystemExit(f"{path.name}:{n}: the source must be an https link")
        if not row["text"]:
            raise SystemExit(f"{path.name}:{n}: no question")
        seen.add(row["id"])
        out.append(row)
    return out


# ---------------------------------------------------------------- the two arms


def claude_cmd(prompt: str, arm: str, cfg: dict) -> list[str]:
    """The same command for both arms; only bayan's --plugin-dir differs. No tools: the answer is prose
    from what the model knows, so neither arm can search the web or read files."""
    if arm not in ARMS:
        raise ValueError(f"unknown arm {arm!r}")
    cmd = [cfg["claude_bin"], "-p", prompt, "--model", cfg["model"], "--output-format", "stream-json",
           "--verbose", "--tools", "", "--strict-mcp-config", "--no-session-persistence",
           "--max-budget-usd", f"{cfg['run_budget']:.2f}"]
    if arm == "bayan":
        cmd[3:3] = ["--plugin-dir", cfg["bayan_dir"]]
    return cmd


def run_env(home: Path) -> dict:
    """A fresh Claude Code and Nexika setup in `home`: the user's plugins, settings and bayan level
    never reach a run. Only the login is copied (by run_one)."""
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("CLAUDE_CODE_", "NEXIKA_", "BAYAN_")) and k != "CLAUDECODE"}
    env.update(CLAUDE_CONFIG_DIR=str(home / "claude"), NEXIKA_HOME=str(home / "nexika"),
               BAYAN_HOME=str(home / "bayan"), BAYAN_LEVEL="developer")
    return env


def parse_stream(raw: str) -> dict:
    """The answer, cost and plugins of one run. Claude Code's own plugins (path "builtin") load in
    both arms: they are part of Claude Code alone, so they are kept apart and never compared."""
    meta = {"result": "", "cost_usd": 0.0, "plugins": [], "builtin_plugins": [], "model": "",
            "is_error": True, "num_turns": 0}
    for line in raw.splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if not isinstance(event, dict):
            continue
        if event.get("type") == "system" and event.get("subtype") == "init":
            meta["model"] = str(event.get("model") or "")
            plugins = [p for p in event.get("plugins") or [] if isinstance(p, dict)]
            meta["plugins"] = sorted(str(p.get("name")) for p in plugins if p.get("path") != "builtin")
            meta["builtin_plugins"] = sorted(str(p.get("name")) for p in plugins
                                             if p.get("path") == "builtin")
        elif event.get("type") == "result":
            meta["result"] = str(event.get("result") or "").strip()
            meta["cost_usd"] = float(event.get("total_cost_usd") or 0)
            meta["is_error"] = bool(event.get("is_error"))
            meta["num_turns"] = int(event.get("num_turns") or 0)
    return meta


def check_run(meta: dict, arm: str) -> tuple[bool, str]:
    """A run counts only with exactly its arm's plugins: bayan alone, or nothing."""
    want = ["bayan"] if arm == "bayan" else []
    if meta["plugins"] != want:
        return False, f"plugins loaded {meta['plugins']}, expected {want}"
    if meta["is_error"]:
        return False, "the run ended with an error"
    if not meta["result"]:
        return False, "no answer"
    return True, ""


def export_bayan(ref: str, dest: Path) -> tuple[Path, str]:
    """bayan as committed at `ref`, so a run never uses uncommitted changes."""
    sha = subprocess.run(["git", "rev-parse", ref], cwd=REPO, capture_output=True, text=True,
                         check=True).stdout.strip()
    archive = subprocess.run(["git", "archive", "--format=tar", sha, "plugins/bayan"], cwd=REPO,
                             capture_output=True, check=True).stdout
    tar_path = dest / "bayan.tar"
    tar_path.write_bytes(archive)
    with tarfile.open(tar_path) as tar:
        tar.extractall(dest, filter="data")
    return dest / "plugins" / "bayan", sha


def run_one(prompt: dict, arm: str, cfg: dict, out: Path) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="bayan-run-") as tmp:
        home, work = Path(tmp) / "home", Path(tmp) / "work"
        (home / "claude").mkdir(parents=True)
        work.mkdir()
        shutil.copy2(cfg["credentials"], home / "claude" / ".credentials.json")
        started = time.time()
        try:
            res = subprocess.run(claude_cmd(prompt["text"], arm, cfg), cwd=work, env=run_env(home),
                                 capture_output=True, text=True, timeout=RUN_TIMEOUT,
                                 stdin=subprocess.DEVNULL)
            raw, code = res.stdout, res.returncode
        except subprocess.TimeoutExpired as exc:
            out_text = exc.stdout or ""
            if isinstance(out_text, bytes):
                out_text = out_text.decode("utf-8", "replace")
            raw, code = out_text, -1
    (out / "stream.jsonl").write_text(raw, encoding="utf-8")
    meta = parse_stream(raw)
    valid, reason = check_run(meta, arm)
    meta.update(id=prompt["id"], arm=arm, valid=valid, invalid_reason=reason, exit_code=code,
                wall_s=round(time.time() - started, 1), model_arg=cfg["model"], nexika_sha=cfg.get("sha", ""))
    (out / "meta.json").write_text(json.dumps(meta, indent=1, ensure_ascii=False), encoding="utf-8")
    if valid:
        (out / "answer.md").write_text(meta["result"] + "\n", encoding="utf-8")
    return meta


def _done(out: Path) -> bool:
    try:
        return bool(json.loads((out / "meta.json").read_text(encoding="utf-8")).get("valid"))
    except (OSError, ValueError, AttributeError):
        return False


def run_all(prompts: list[dict], cfg: dict, base: Path, run=run_one) -> float:
    """Every prompt in both arms, in a shuffled order, skipping runs already done. Stops before a run
    that could take the spend past the budget. Returns what this call spent."""
    order = [(p, arm) for p in prompts for arm in ARMS]
    random.Random(SEED).shuffle(order)
    spent = 0.0
    for n, (prompt, arm) in enumerate(order, 1):
        out = base / "runs" / f"{prompt['id']}-{arm}"
        if _done(out):
            continue
        if spent + cfg["run_budget"] > cfg["budget"] + 1e-9:
            say(f"stopping: ${spent:.2f} spent, the next run could pass the ${cfg['budget']:.2f} budget")
            break
        meta = run(prompt, arm, cfg, out)
        spent += float(meta.get("cost_usd") or 0)
        flag = "" if meta.get("valid") else f"  INVALID: {meta.get('invalid_reason')}"
        say(f"[{n}/{len(order)}] {prompt['id']} {arm}: ${float(meta.get('cost_usd') or 0):.3f}{flag}")
    return spent


@contextlib.contextmanager
def paid_lock():
    """One paid benchmark at a time on this machine (benchmarks/agent uses the same lock)."""
    import fcntl

    PAID_LOCK.parent.mkdir(parents=True, exist_ok=True)
    with open(PAID_LOCK, "w") as fh:
        try:
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise SystemExit(f"another paid benchmark holds {PAID_LOCK}") from None
        yield


# ---------------------------------------------------------------- blind pairs


def assign(ids: list[str], seed: int = SEED) -> dict:
    """Which arm is answer x and which is y, per prompt. The page also swaps left and right per judge."""
    rng = random.Random(seed)
    key = {}
    for pid in ids:
        first, second = ("bayan", "plain") if rng.random() < 0.5 else ("plain", "bayan")
        key[pid] = {"x": first, "y": second}
    return key


def page_pairs(prompts: list[dict], answers: dict, key: dict) -> list[dict]:
    out = []
    for p in prompts:
        if p["id"] not in key or any((p["id"], arm) not in answers for arm in ARMS):
            continue
        k = key[p["id"]]
        out.append({"id": p["id"], "lang": p["lang"], "question": p["text"], "url": p["url"],
                    "source": p["source"], "x": answers[(p["id"], k["x"])], "y": answers[(p["id"], k["y"])]})
    return out


def build_page(pairs: list[dict]) -> str:
    data = json.dumps(pairs, ensure_ascii=False).replace("<", "\\u003c")
    return PAGE.read_text(encoding="utf-8").replace("/*PAIRS*/[]", data, 1)


# ---------------------------------------------------------------- score


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if n == 0:
        return 0.0, 1.0
    p = k / n
    centre = (p + z * z / (2 * n)) / (1 + z * z / n)
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return max(0.0, centre - half), min(1.0, centre + half)


def _tally() -> dict:
    return {"bayan": 0, "plain": 0, "ties": 0}


def _rate(t: dict) -> dict:
    decided = t["bayan"] + t["plain"]
    lo, hi = wilson(t["bayan"], decided)
    return {**t, "decided": decided, "rate": t["bayan"] / decided if decided else 0.0, "ci": [lo, hi]}


def score(judges: list[dict], key: dict, langs: dict) -> dict:
    total, by_lang = _tally(), {lang: _tally() for lang in LANGS}
    wrong, skipped, counted = {"bayan": 0, "plain": 0}, 0, set()
    for j in judges:
        for pid, vote in (j.get("votes") or {}).items():
            pick = vote.get("pick") if isinstance(vote, dict) else None
            if pid not in key or pick not in ("x", "y", "tie"):
                skipped += 1
                continue
            counted.add(str(j.get("judge")))
            slot = "ties" if pick == "tie" else key[pid][pick]
            total[slot] += 1
            by_lang.setdefault(langs.get(pid, "?"), _tally())[slot] += 1
            for side in set(vote.get("wrong") or []) & {"x", "y"}:
                wrong[key[pid][side]] += 1
    report = _rate(total)
    report.update(by_lang={lang: _rate(t) for lang, t in by_lang.items()}, wrong=wrong, skipped=skipped,
                  judges=len(counted))
    report["beats_noise"] = report["ci"][0] > 0.5
    report["passes"] = (report["decided"] >= PASS_VOTES and report["rate"] >= PASS_RATE - 1e-9
                        and wrong["bayan"] <= wrong["plain"])
    return report


def encode_code(sent: dict) -> str:
    raw = json.dumps(sent, ensure_ascii=False, separators=(",", ":")).encode()
    return CODE_PREFIX + base64.urlsafe_b64encode(raw).decode().rstrip("=")


def decode_code(code: str) -> dict:
    code = code.strip()
    if not code.startswith(CODE_PREFIX):
        raise ValueError("not a bayan results code")
    body = code[len(CODE_PREFIX):]
    try:
        data = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
    except (ValueError, TypeError) as exc:
        raise ValueError(f"damaged results code: {exc}") from None
    if not isinstance(data, dict):
        raise ValueError("damaged results code")
    return data


def markdown(report: dict) -> str:
    def pct(x: float) -> str:
        return f"{x * 100:.0f}%"

    rows = [("all", report)] + [(lang, r) for lang, r in report["by_lang"].items()
                                if r["decided"] or r["ties"]]
    lines = ["| | bayan preferred | plain preferred | no difference | bayan's share | 95% interval |",
             "|---|---|---|---|---|---|"]
    for name, r in rows:
        lines.append(f"| {name} | {r['bayan']} | {r['plain']} | {r['ties']} | {pct(r['rate'])} | "
                     f"{pct(r['ci'][0])} to {pct(r['ci'][1])} |")
    verdict = "meets" if report["passes"] else "does not meet"
    noise = "beats noise" if report["beats_noise"] else "does not beat noise (the interval includes 50%)"
    lines += ["", f"{report['judges']} judges. Answers flagged as wrong: bayan {report['wrong']['bayan']}, "
                  f"plain {report['wrong']['plain']}. Votes left out: {report['skipped']}.",
              f"bayan {verdict} its pass line (at least {pct(PASS_RATE)} of at least {PASS_VOTES} decided "
              f"votes, flagged no more often than plain), and {noise}."]
    return "\n".join(lines)


# ---------------------------------------------------------------- commands


def cmd_gen(args) -> None:
    prompts = load_prompts()
    counts = {lang: sum(p["lang"] == lang for p in prompts) for lang in LANGS}
    short = [f"{lang}: {n} of {PER_LANG}" for lang, n in counts.items() if n < PER_LANG]
    if short:
        raise SystemExit(f"{PROMPTS.name} is not complete ({', '.join(short)}); nothing was run")
    base = Path(args.out)
    base.mkdir(parents=True, exist_ok=True)
    with paid_lock(), tempfile.TemporaryDirectory(prefix="bayan-export-") as tmp:
        bayan_dir, sha = export_bayan(args.ref, Path(tmp))
        cfg = {"model": args.model, "budget": args.budget, "run_budget": args.run_budget,
               "bayan_dir": str(bayan_dir), "sha": sha, "claude_bin": shutil.which("claude") or "claude",
               "credentials": str(Path.home() / ".claude" / ".credentials.json")}
        say(f"bayan from {sha[:7]}, model {args.model}, budget ${args.budget:.2f}")
        spent = run_all(prompts, cfg, base)
    done = sum(_done(base / "runs" / f"{p['id']}-{arm}") for p in prompts for arm in ARMS)
    say(f"spent ${spent:.2f}; {done} of {2 * len(prompts)} runs done")


def cmd_pairs(args) -> None:
    base = Path(args.out)
    prompts = load_prompts()
    answers = {}
    for p in prompts:
        for arm in ARMS:
            path = base / "runs" / f"{p['id']}-{arm}" / "answer.md"
            if path.is_file():
                answers[(p["id"], arm)] = path.read_text(encoding="utf-8").strip()
    key_path = base / "key.json"
    key = json.loads(key_path.read_text()) if key_path.is_file() else assign([p["id"] for p in prompts])
    key_path.write_text(json.dumps(key, indent=1))
    pairs = page_pairs(prompts, answers, key)
    (base / "pairs.json").write_text(json.dumps(pairs, indent=1, ensure_ascii=False), encoding="utf-8")
    (base / "judge.html").write_text(build_page(pairs), encoding="utf-8")
    say(f"{len(pairs)} pairs of {len(prompts)} prompts; page: {base / 'judge.html'}")


def cmd_score(args) -> None:
    base = Path(args.out)
    key = json.loads((base / "key.json").read_text())
    langs = {p["id"]: p["lang"] for p in load_prompts()}
    judges = json.loads(Path(args.votes).read_text(encoding="utf-8"))
    for path in args.codes:
        for line in Path(path).read_text(encoding="utf-8").splitlines():
            if line.strip():
                judges.append(decode_code(line))
    report = score(judges, key, langs)
    print(json.dumps(report, indent=1) if args.json else markdown(report))


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--out", default=str(DEFAULT_OUT), help="runs, key and page (default %(default)s)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    g = sub.add_parser("gen", help="answer every prompt in both arms (paid model calls)")
    g.add_argument("--model", required=True)
    g.add_argument("--budget", type=float, required=True, help="stop before spending more than this, in USD")
    g.add_argument("--run-budget", type=float, default=0.25, help="the most one run may spend")
    g.add_argument("--ref", default="HEAD", help="the commit bayan is taken from")
    sub.add_parser("pairs", help="the blind key, the pairs and the judging page")
    s = sub.add_parser("score", help="the report from the votes")
    s.add_argument("votes", help="a JSON list of {judge, votes} read from the page's store")
    s.add_argument("codes", nargs="*", help="files of results codes sent by judges without an account")
    s.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    {"gen": cmd_gen, "pairs": cmd_pairs, "score": cmd_score}[args.cmd](args)


if __name__ == "__main__":
    main()
