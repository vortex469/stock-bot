"""v0.8 §6.1 acceptance on the fixture (offline): one PASS/FAIL line per ID.

    STOCKLENS_NODE=<node> .venv/bin/python scripts/acceptance_v08_fixture.py [--d4]

Runs the mapped pytest node ids once (isolation guard on, fixture data in
tmp_path) and folds the results per criterion. --d4 also runs the
Playwright structural checks (scripts/smoke/intel_screens.py --no-shots,
needs LD_LIBRARY_PATH for Chromium). Exit 1 if any ID fails or has no
evidence.
"""
from __future__ import annotations

import os
import pathlib
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET

ROOT = pathlib.Path(__file__).resolve().parents[1]

PI = "tests/test_portfolio_intel.py::"
RU = "tests/test_portfolio_intel_rules.py::"
WE = "tests/test_portfolio_intel_web.py::"
WO = "tests/test_portfolio_intel_wording.py::"
VI = "tests/test_intel_view.py::"
SK = "tests/test_hermes_skill.py::"

MAP: dict[str, list[str]] = {
    "A1": [PI + "test_allocation_sums_to_100_when_all_priced", PI + "test_allocation_by_holding_hand_values"],
    "A2": [PI + "test_lookthrough_fxa_overlap_and_lower_bound"],
    "A3": [PI + "test_lookthrough_sectors_canonical_and_unclassified"],
    "A4": [PI + "test_partial_prices_total_none_with_coverage", PI + "test_partial_prices_limitation"],
    "C1": [PI + "test_concentration_hand_values"],
    "C2": [PI + "test_concentration_flags_strictly_above_and_factual", PI + "test_threshold_validation",
           PI + "test_threshold_config_partial_keys_take_defaults", WE + "test_config_get_put_validation",
           "tests/test_portfolio_intel_data.py::test_save_and_load_thresholds"],
    "I1": [PI + "test_ttm_recorded_split_and_opening_note"],
    "I2": [PI + "test_ttm_market_credits_only_shares_held_on_ex_date"],
    "I3": [PI + "test_forward_point_range_variable", PI + "test_forward_overdue_is_none"],
    "I4": [PI + "test_yield_on_cost"],
    "I5": [PI + "test_calendar_only_provider_dates"],
    "I6": [PI + "test_roc_status_and_option_income_note"],
    "F1": [PI + "test_twr_hand_checked_with_buys_sell_distributions"],
    "F2": [PI + "test_benchmark_twr_and_same_flows"],
    "F3": [PI + "test_opening_balance_history_limited_frozen_text"],
    "F4": [PI + "test_dollar_gain_matches_portfolio_route"],
    "R1": [PI + "test_risk_hand_values_1y", PI + "test_beta_sanity_exact"],
    "R2": [PI + "test_correlation_symmetric_diag_and_overlap"],
    "R3": [PI + "test_short_history_excluded_renormalized"],
    "Q1": [PI + "test_quality_weighted_over_scored_only"],
    "Q2": [PI + "test_distress_list_fxb_only"],
    "P1": [WO + "test_payload_strings_have_no_trade_language", WO + "test_cli_text_has_no_trade_language",
           WO + "test_constant_texts", VI + "test_view_has_no_plotly_and_no_trade_language"],
    "P2": [RU + "test_no_zero_where_input_missing", RU + "test_missing_quote_gives_none_and_note",
           RU + "test_missing_package_gives_none_and_note", RU + "test_missing_history"],
    "P3": [RU + "test_every_section_has_as_of_sources_errors_notes"],
    "P4": [RU + "test_same_snapshot_byte_identical_json"],
    "P5": [RU + "test_rows_and_prices_after_as_of_change_nothing", RU + "test_truncated_histories_equal_full"],
    "D1": [WE + "test_routes_require_session", WE + "test_intelligence_route_422",
           WE + "test_config_get_put_validation", WE + "test_empty_portfolio_200",
           WE + "test_intelligence_route_200_with_fixture"],
    "D2": [WE + "test_cli_intel_text_and_json", WE + "test_cli_intel_usage_errors_exit_2",
           WE + "test_cli_intel_config"],
    "D3": [VI + "test_paints_all_panels_with_banner", VI + "test_none_renders_dash_with_note_never_zero",
           VI + "test_direct_lookthrough_toggle", VI + "test_tap_shows_source"],
    "D5": [SK + "test_no_trade_language_in_intel_text", SK + "test_v05_owner_only_list_unchanged",
           SK + "test_threshold_writes_are_do_not_run"],
}


def main() -> int:
    nodes = sorted({n for ns in MAP.values() for n in ns})
    with tempfile.TemporaryDirectory(prefix="sl-acc-") as td:
        xml = pathlib.Path(td) / "junit.xml"
        subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
                        f"--junitxml={xml}", *nodes], cwd=ROOT, capture_output=True, text=True)
        status: dict[str, str] = {}
        if xml.exists():
            for tc in ET.parse(xml).iter("testcase"):
                f = tc.get("file") or tc.get("classname", "").replace(".", "/") + ".py"
                key = f"{f}::{tc.get('name').split('[')[0]}"      # parametrized cases fold together
                bad = tc.find("failure") is not None or tc.find("error") is not None
                skip = tc.find("skipped") is not None
                now = "fail" if bad else ("skip" if skip else "pass")
                rank = {"fail": 2, "skip": 1, "pass": 0}
                if key not in status or rank[now] > rank[status[key]]:
                    status[key] = now
    fails = 0
    for cid, ns in MAP.items():
        res = [status.get(n, "missing") for n in ns]
        ok = all(r == "pass" for r in res)
        why = "" if ok else " (" + ", ".join(f"{n.split('::')[-1]}={r}" for n, r in zip(ns, res) if r != "pass") + ")"
        print(f"{cid:<3} {'PASS' if ok else 'FAIL'}  {len(ns)} test(s){why}")
        fails += not ok
    total = len(MAP)
    if "--d4" in sys.argv:
        r = subprocess.run([sys.executable, str(ROOT / "scripts" / "smoke" / "intel_screens.py"), "--no-shots"],
                           cwd=ROOT, capture_output=True, text=True, env=os.environ.copy())
        ok = r.returncode == 0
        print(f"D4  {'PASS' if ok else 'FAIL'}  Playwright structural checks, 4 viewports")
        if not ok:  # fixture data only: safe to show; a missing Chromium lib must be visible
            print("\n".join((r.stdout + r.stderr).strip().splitlines()[-15:]))
        fails += not ok
        total += 1
    print(f"summary: {total - fails}/{total} PASS")
    return 1 if fails else 0


if __name__ == "__main__":
    raise SystemExit(main())
