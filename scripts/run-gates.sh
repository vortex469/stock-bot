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
#
# Sandbox mode (STOCKLENS_GATES_SANDBOX=1, set by the Hermes "stocklens"
# profile): the owner-environment checks cannot run inside the sandbox, which
# hides the owner's ledger and ~/.hermes. Gate 1 then deselects owner_env tests
# (any OTHER skip still fails), and gate 5 is not run. Both are listed as
# "OWNER" in the summary, and the owner runs them outside the sandbox
# (`scripts/run-gates.sh` with no flag). Sandbox mode refuses to run where
# the real ~/.hermes is visible (anything besides the sandbox's "profiles"
# path), so it cannot stand in for a full run on the host.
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
STOCKLENS_SCHWAB_DIR="$(mktemp -d -t stocklens-gates-schwab.XXXXXX)" || exit 2
export STOCKLENS_SCHWAB_DIR            # an empty folder: no gate uses the owner's Schwab login
trap 'rm -rf -- "$STOCKLENS_SCHWAB_DIR"' EXIT
unset INTEL_SCREENS_PORT               # D4 picks its own free port
SANDBOX="${STOCKLENS_GATES_SANDBOX:-0}"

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
if [[ "$SANDBOX" == 1 ]]; then
    OWNER_HOME="$(getent passwd "$(id -un)" | cut -d: -f6)"
    # The sandbox hides ~/.hermes behind an empty tmpfs that holds only the
    # path down to the active profile ("profiles"). Anything else in there
    # means the real ~/.hermes is visible: this is the host, not the sandbox.
    HERMES_SEEN="$(find "$OWNER_HOME/.hermes" -mindepth 1 -maxdepth 1 ! -name profiles -printf '%f\n' 2>/dev/null | head -3 | tr '\n' ' ')"
    [[ -n "$HERMES_SEEN" ]] && die "STOCKLENS_GATES_SANDBOX=1 but the real $OWNER_HOME/.hermes is visible ($HERMES_SEEN...): sandbox mode runs only inside the Hermes sandbox; run the full gates without it"
    echo "preflight: SANDBOX MODE — owner checks (gate 5, owner_env tests) are listed, not run"
fi
echo "preflight: node $NODE_V ($STOCKLENS_NODE); Chromium launches (libs $CHROMIUM_LIBS)"

# -- gates ------------------------------------------------------------------- #
declare -a RESULTS=()
FAILED=0

declare -a OWNER=()
record() {  # record NAME STATUS
    RESULTS+=("$(printf '%-34s %s' "$1" "$2")")
    [[ "$2" == PASS ]] || FAILED=1
}
owner() {  # owner NAME WHAT: not run here; the owner runs it outside the sandbox
    RESULTS+=("$(printf '%-34s %s' "$1" "OWNER (not run in the sandbox: $2)")")
    OWNER+=("$1")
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

if [[ "$SANDBOX" == 1 ]]; then
    pytest_gate "1 offline suite (sandbox)"  tests/ -m "not network and not owner_env"
    owner       "1b owner_env tests"         "installed Hermes skill"
else
    pytest_gate "1 offline suite"            tests/
fi
pytest_gate "2 network suite"                tests/ -m network
cmd_gate    "3 verify --offline"             "$PY" -m stocklens verify --offline
cmd_gate    "4 integration smoke (live)"     "$PY" scripts/smoke/intel_smoke.py
if [[ "$SANDBOX" == 1 ]]; then
    owner   "5 live acceptance (ro copy)"    "owner's ledger is hidden"
else
    cmd_gate "5 live acceptance (ro copy)"   "$PY" scripts/acceptance_v08_live.py
fi
cmd_gate    "6 fixture acceptance + D4"      "$PY" scripts/acceptance_v08_fixture.py --d4

echo; echo "== summary"
printf '%s\n' "${RESULTS[@]}"
if (( FAILED )); then echo "gates: FAIL"; exit 1; fi
if (( ${#OWNER[@]} )); then
    echo "gates: PASS IN SANDBOX MODE — owner checks pending: ${OWNER[*]}"
    exit 0
fi
echo "gates: ALL PASS"
