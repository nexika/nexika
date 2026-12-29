#!/bin/sh
# barq's guardrail run (#452): pilot 2's 100 tasks, arm A (no plugins) and arm barq (barq only),
# one run each, Sonnet, everything else the same. Paid. One batch of 10 tasks at a time, each under
# the shared paid-run lock, and none started when the worst case of the batch could cross the limit.
#
#   sh benchmarks/barq/run.sh            # the full run (about $14 expected)
#   LIMIT=55 sh benchmarks/barq/run.sh   # total USD the run may reach (default 55)
#
# A batch of 10 tasks is 20 runs. Each run is capped at CAP dollars and tried at most ATTEMPTS
# times, so a batch can never cost more than 20 * CAP * ATTEMPTS. Results: $AGENTBENCH_HOME.
set -eu

REPO=$(cd "$(dirname "$0")/../.." && pwd)
BENCH="$HOME/nexika-bench"
export AGENTBENCH_HOME="${AGENTBENCH_HOME:-$BENCH/barq-452}"
LIMIT="${LIMIT:-55}"
CAP=0.50       # USD per run; the dearest of pilot 2's 200 A and haris+barq runs cost $0.28
ATTEMPTS=2
BATCH=10
PYTHON="${PYTHON:-$BENCH/venv/bin/python}"   # a python with swebench, for grading
PILOT="$REPO/benchmarks/agent/pilot-2.json"

# Without swebench every task's gold patch "fails" and the whole list is excluded, so check first.
"$PYTHON" -c 'import swebench.harness.run_evaluation' || { echo "no swebench in $PYTHON" >&2; exit 1; }
[ -s "$BENCH/.token" ] || { echo "no token in $BENCH/.token" >&2; exit 1; }
CLAUDE_CODE_OAUTH_TOKEN=$(cat "$BENCH/.token")
export CLAUDE_CODE_OAUTH_TOKEN
mkdir -p "$AGENTBENCH_HOME"

total=$(python3 -c 'import json,sys; print(len(json.load(open(sys.argv[1]))["instance_ids"]))' "$PILOT")
start=0
while [ "$start" -lt "$total" ]; do
    spent=$(python3 "$REPO/benchmarks/barq/compare.py" --home "$AGENTBENCH_HOME" --spent)
    if python3 -c 'import sys; s, cap, n, a, lim = map(float, sys.argv[1:]); sys.exit(s + 2 * n * cap * a <= lim)' \
        "$spent" "$CAP" "$BATCH" "$ATTEMPTS" "$LIMIT"; then
        echo "stopping before tasks $start+: spent \$$spent, a batch could reach the \$$LIMIT limit" >&2
        exit 2
    fi
    ids=$(python3 -c 'import json,sys; ids = json.load(open(sys.argv[1]))["instance_ids"]
print(" ".join(ids[int(sys.argv[2]):int(sys.argv[2]) + int(sys.argv[3])]))' "$PILOT" "$start" "$BATCH")
    echo "== tasks $start-$((start + BATCH - 1)), spent so far \$$spent" >&2
    # shellcheck disable=SC2086  # ids are SWE-bench instance ids, one word each
    flock "$BENCH/.paid.lock" python3 "$REPO/benchmarks/agent/bench.py" --pilot "$PILOT" pipeline \
        --model sonnet --arms A,barq --runs 1 --jobs 3 --budget "$CAP" --max-attempts "$ATTEMPTS" \
        --python "$PYTHON" --workers 3 --test-timeout 900 --only $ids
    start=$((start + BATCH))
done
python3 "$REPO/benchmarks/barq/compare.py" --home "$AGENTBENCH_HOME"
