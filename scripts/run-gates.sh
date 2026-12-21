#!/usr/bin/env bash
# StockLens release gates (v0.8 contract §6.3, gates 1-6), in order.
#
#   scripts/run-gates.sh
#
# Sets the two environment dependencies the gates need and checks them
# BEFORE anything runs; a missing one is a hard failure, never a skip:
#   STOCKLENS_NODE   JS runtime for the app.js / sw.js tests
#                    (default: the Hermes node below; override by exporting it)
#   LD_LIBRARY_PATH  gains Chromium's shared libraries for Playwright (D4)
#                    (default dir below; override with STOCKLENS_CHROMIUM_LIBS)
#
# Gates:
#   1 offline suite (isolation guard on; ANY skipped test fails the gate)
#   2 network suite (-m network; ANY skip fails the gate)
#   3 stocklens verify --offline
#   4 integration smoke on a temp server (scripts/smoke/intel_smoke.py, live)
#   5 live acceptance on a read-only copy of the ledger (PASS/FAIL lines only)
#   6 fixture acceptance §6.1 + D4 Playwright structural checks
#
# Every gate runs even after an earlier one fails, so one run shows the
# whole picture. Exit 0 only if every gate passed; 2 if a dependency is
# missing (no gate is run then).
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
PY="$ROOT/.venv/bin/python"

DEFAULT_NODE="$HOME/.hermes/tools/node-26.15.1-linux-x64/bin/node"
DEFAULT_CHROMIUM_LIBS="$HOME/projects/proxmox-monitor-benchmark/.tools/pw-browsers/libs/usr/lib/x86_64-linux-gnu"

export STOCKLENS_NODE="${STOCKLENS_NODE:-$DEFAULT_NODE}"
CHROMIUM_LIBS="${STOCKLENS_CHROMIUM_LIBS:-$DEFAULT_CHROMIUM_LIBS}"
export LD_LIBRARY_PATH="$CHROMIUM_LIBS${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
export STOCKLENS_TEST_GUARD=1          # the isolation guard is never off in a gate run
unset INTEL_SCREENS_PORT               # D4 picks its own free port

die() { echo "MISSING DEPENDENCY: $*" >&2; echo "gates: NOT RUN" >&2; exit 2; }

# -- preflight: every dependency must actually work ------------------------- #
[[ -x "$PY" ]] || die "$PY not found (create the venv)"
[[ -x "$STOCKLENS_NODE" ]] || die "STOCKLENS_NODE=$STOCKLENS_NODE is not an executable file"
NODE_V="$("$STOCKLENS_NODE" --version 2>&1)" || die "STOCKLENS_NODE=$STOCKLENS_NODE does not run: $NODE_V"
[[ -d "$CHROMIUM_LIBS" ]] || die "Chromium library dir $CHROMIUM_LIBS does not exist (set STOCKLENS_CHROMIUM_LIBS)"
CHROME_ERR="$("$PY" - <<'EOF' 2>&1
from playwright.sync_api import sync_playwright
with sync_playwright() as p:
    b = p.chromium.launch()
    b.close()
EOF
)" || die "Chromium does not launch with LD_LIBRARY_PATH=$CHROMIUM_LIBS:
$(printf '%s\n' "$CHROME_ERR" | tail -15)"
echo "preflight: node $NODE_V ($STOCKLENS_NODE); Chromium launches (libs $CHROMIUM_LIBS)"

# -- gates ------------------------------------------------------------------- #
declare -a RESULTS=()
FAILED=0

record() {  # record NAME STATUS
    RESULTS+=("$(printf '%-34s %s' "$1" "$2")")
    [[ "$2" == PASS ]] || FAILED=1
}

pytest_gate() {  # pytest_gate NAME pytest-args...
    local name="$1"; shift
    echo; echo "== $name"
    local out rc
    out="$("$PY" -m pytest -q -p no:cacheprovider -rs "$@" 2>&1)"; rc=$?
    printf '%s\n' "$out" | tail -25
    if (( rc != 0 )); then
        record "$name" "FAIL (pytest exit $rc)"
    elif printf '%s\n' "$out" | tail -1 | grep -qE '[0-9]+ skipped'; then
        record "$name" "FAIL (tests skipped: a gate may not skip)"
    else
        record "$name" PASS
    fi
}

cmd_gate() {  # cmd_gate NAME command...
    local name="$1"; shift
    echo; echo "== $name"
    if "$@"; then record "$name" PASS; else record "$name" "FAIL (exit $?)"; fi
}

pytest_gate "1 offline suite"                tests/
pytest_gate "2 network suite"                tests/ -m network
cmd_gate    "3 verify --offline"             "$PY" -m stocklens verify --offline
cmd_gate    "4 integration smoke (live)"     "$PY" scripts/smoke/intel_smoke.py
cmd_gate    "5 live acceptance (ro copy)"    "$PY" scripts/acceptance_v08_live.py
cmd_gate    "6 fixture acceptance + D4"      "$PY" scripts/acceptance_v08_fixture.py --d4

echo; echo "== summary"
printf '%s\n' "${RESULTS[@]}"
if (( FAILED )); then echo "gates: FAIL"; exit 1; fi
echo "gates: ALL PASS"
