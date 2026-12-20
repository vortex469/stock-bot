"""§6.2 live acceptance script, exercised offline in --fixture-selftest mode.

The real ledger is never involved: the script builds the fixture ledger as a
pretend "real" file in its own temp dir and uses FixtureFetch. Pins: all
PASS on the fixture; corrupted figures turn the matching IDs FAIL; output is
only `ID PASS|FAIL reason` lines (no symbols, no figures)."""
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "acceptance_v08_live.py"
LINE = re.compile(r"^([A-Z0-9]{2,5})\s+(PASS|FAIL)  (.+)$")
FIXTURE_SYMBOLS = ("FXA", "FXB", "FXE1", "FXE2", "ZZQ")
HAND_VALUES = ("19660", "19,660", "45.27", "30.52", "20.14", "4.07", "3403", "0.3403", "2.93",
               "25.06", "4.37", "20.69", "5600", "5,600", "2104", "2518", "18173", "12.78", "0.82",
               "15.87", "64.9", "69.48", "360")


def reasons(out):
    return {m.group(1): m.group(3) for m in map(LINE.match, out.splitlines()) if m}


def run(*extra):
    return subprocess.run([sys.executable, str(SCRIPT), "--fixture-selftest", *extra],
                          cwd=ROOT, capture_output=True, text=True, timeout=300)


def test_selftest_all_pass_and_output_is_pass_fail_only():
    r = run()
    assert r.returncode == 0, r.stdout
    lines = r.stdout.strip().splitlines()
    assert lines[-1] == "summary: 26/26 PASS"
    assert r.stderr == ""
    for ln in lines[:-1]:
        assert LINE.match(ln), ln
        assert not any(s in ln for s in FIXTURE_SYMBOLS + HAND_VALUES), ln
    # reasons are fixed texts: the same whatever the data (compare a corrupted run)
    assert reasons(r.stdout) == reasons(run("--corrupt").stdout)


def test_corrupted_figures_fail_the_matching_ids():
    r = run("--corrupt")
    assert r.returncode == 1
    status = {ln.split()[0]: ln.split()[1] for ln in r.stdout.splitlines() if not ln.startswith("summary")}
    for cid in ("C1", "C2", "I6", "F4", "R2", "P1"):
        assert status[cid] == "FAIL", cid
    assert status["SAFE"] == "PASS" and status["A1"] == "PASS"
    assert r.stderr == ""
