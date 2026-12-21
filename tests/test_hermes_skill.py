"""D5 — Hermes skill read-only section (v0.8 §5.4, P1, P11).

docs/hermes/SKILL.md is the source of truth (installed by
scripts/install-hermes-skill.sh). The live copy is compared only when present.
"""
import os
import re
from pathlib import Path

import pytest

from test_portfolio_intel_wording import banned_hits

ROOT = Path(__file__).resolve().parent.parent
REPO_SKILL = ROOT / "docs" / "hermes" / "SKILL.md"
INSTALL = ROOT / "scripts" / "install-hermes-skill.sh"

OWNER_ONLY_V05 = (
    "**Owner-only — do not run:** `stocklens portfolio edit`, `portfolio delete`, `portfolio undo`, "
    "`portfolio import` without `--dry-run`, `portfolio undo-import` (and the dashboard's Edit/Delete/Undo). "
    "You may list (`portfolio list`, newest first with ids), add, record dividends and preview an import "
    "(`portfolio import --file F [--opening-date D] --dry-run`); the user imports via the dashboard's "
    "Preview → Confirm or the CLI themselves; if a transaction looks wrong, tell the user its id and what "
    "to change instead of changing it."
)


def skill_text() -> str:
    return REPO_SKILL.read_text()


def intel_section(text: str) -> str:
    i = text.index("### Portfolio intelligence (v0.8) — read-only")
    j = text.index("\n### ", i + 10)
    return text[i:j]


def intel_lines(text: str) -> str:
    """Every intelligence-specific line: the section, the command-map row, the v0.8 API line."""
    rows = [ln for ln in text.splitlines()
            if ln.startswith("| Portfolio intelligence (v0.8") or ln.startswith("- v0.8 API:")]
    return intel_section(text) + "\n" + "\n".join(rows)


def test_section_present_and_complete():
    t = skill_text()
    s = intel_section(t)
    assert "stocklens portfolio intel" in s and "--json" in s
    assert "limitations" in s and "as_of" in s and "sources" in s
    assert "never estimate" in s
    assert sum(ln.startswith("| Portfolio intelligence (v0.8") for ln in t.splitlines()) == 1
    assert sum(ln.startswith("- v0.8 API:") for ln in t.splitlines()) == 1


def test_no_trade_language_in_intel_text():
    assert banned_hits(intel_lines(skill_text())) == []


def test_threshold_writes_are_do_not_run():
    s = intel_section(skill_text())
    m = re.search(r"\*\*Owner-only — do not run:\*\*([^\n]*)", s)
    assert m and "intel-config --set" in m.group(1) and "PUT /api/portfolio/intelligence/config" in m.group(1)
    row = next(ln for ln in skill_text().splitlines() if ln.startswith("| Portfolio intelligence (v0.8"))
    assert "never with `--set`" in row


def test_v05_owner_only_list_unchanged():
    assert skill_text().count(OWNER_ONLY_V05) == 1


def test_install_script_path_variable_and_backup():
    sh = INSTALL.read_text()
    first = [ln for ln in sh.splitlines() if ln and not ln.startswith("#")]
    assert first[0] == "set -euo pipefail"
    assert first[1].startswith('HERMES_SKILL_PATH="${HERMES_SKILL_PATH:-')
    assert ".bak-$(date -u" in sh and "docs/hermes/SKILL.md" in sh
    assert os.access(INSTALL, os.X_OK)


def test_install_script_backs_up_then_installs(tmp_path):
    import subprocess
    live = tmp_path / "skills" / "SKILL.md"
    live.parent.mkdir()
    live.write_text("old skill\n")
    env = dict(os.environ, HERMES_SKILL_PATH=str(live))
    out = subprocess.run(["bash", str(INSTALL)], env=env, capture_output=True, text=True, check=True).stdout
    assert live.read_text() == skill_text()
    baks = list(live.parent.glob("SKILL.md.bak-*"))
    assert len(baks) == 1 and baks[0].read_text() == "old skill\n"
    assert "backup:" in out and "installed:" in out
    again = subprocess.run(["bash", str(INSTALL)], env=env, capture_output=True, text=True, check=True).stdout
    assert "already up to date" in again and len(list(live.parent.glob("SKILL.md.bak-*"))) == 1


def test_install_script_check_mode(tmp_path):
    import subprocess
    live = tmp_path / "SKILL.md"
    env = dict(os.environ, HERMES_SKILL_PATH=str(live))
    run = lambda: subprocess.run(["bash", str(INSTALL), "--check"], env=env, capture_output=True, text=True)
    assert run().returncode == 3                     # not installed
    live.write_text("other\n")
    assert run().returncode == 1                     # differs
    live.write_text(skill_text())
    assert run().returncode == 0
    assert live.read_text() == skill_text()          # --check never writes


@pytest.mark.owner_env
def test_live_skill_matches_repo():
    """Compare the installed skill with the repo copy (owner environment).

    The conftest guard forbids this process from opening anything under
    ~/.hermes (it holds credentials), so the comparison runs as the install
    script's read-only `--check` in a subprocess. FAILS when not installed
    (a missing dependency is never a skip); sandboxed gate runs deselect it
    (owner_env) and list it as an owner check instead."""
    import subprocess
    env = {k: v for k, v in os.environ.items() if k != "HERMES_SKILL_PATH"}
    res = subprocess.run(["bash", str(INSTALL), "--check"], env=env, capture_output=True, text=True)
    if res.returncode == 3:
        pytest.fail("live Hermes skill not installed (run scripts/install-hermes-skill.sh)", pytrace=False)
    assert res.returncode == 0, res.stdout + res.stderr + " (run scripts/install-hermes-skill.sh)"
