"""v0.8 §6.2 live acceptance on a READ-ONLY COPY of the owner's ledger.

    .venv/bin/python scripts/acceptance_v08_live.py [--db PATH] [--lookback 3y]
    .venv/bin/python scripts/acceptance_v08_live.py --fixture-selftest   # checks vs fixture, offline

Not part of pytest. Steps:
  1. SHA-256 + mtime of the real ledger (read-only), then a copy with the
     SQLite backup API from a `mode=ro` connection into a temp dir. The copy
     is chmod 0444 and opened only through `mode=ro` connections.
  2. From then on an audit hook refuses ANY access to the real data folder.
  3. Composes intelligence with live quotes / packages / histories.
  4. Checks the §6.1 IDs that apply to live data with invariants (sums,
     ranges, None-with-note, as-of/source, banned phrases), never expected
     values.
  5. Prints ONLY `ID  PASS|FAIL  <generic reason>` lines and a summary.
     stdout/stderr of the engine are discarded at the file-descriptor level,
     logging is disabled, exception messages are never printed (type names
     only): no symbols, quantities, prices, values or weights leave this
     process.
  6. SAFE: the real file's SHA-256 and mtime are unchanged.
Exit 0 only if every line is PASS.
"""
from __future__ import annotations

import hashlib
import math
import os
import pathlib
import re
import sqlite3
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[1]
_OUT = os.fdopen(os.dup(1), "w", buffering=1)          # the ONLY output channel
LINES: list[tuple[str, bool, str]] = []


def say(cid: str, ok: bool, why: str = "") -> None:
    LINES.append((cid, ok, why))
    _OUT.write(f"{cid:<4} {'PASS' if ok else 'FAIL'}  {why}\n")


def _arg(name, default):
    if name in sys.argv:
        i = sys.argv.index(name)
        return sys.argv[i + 1]
    return default


SELFTEST = "--fixture-selftest" in sys.argv     # validates the checks: fixture ledger + FixtureFetch
LOOKBACK = _arg("--lookback", "1y" if SELFTEST else "3y")
TMP = pathlib.Path(tempfile.mkdtemp(prefix="sl-v08-live-"))
if SELFTEST:
    REAL_DB = TMP / "pretend-real" / "portfolio.db"
else:
    REAL_DB = pathlib.Path(os.path.expanduser(_arg("--db", "~/stock-analyst/data/portfolio.db"))).resolve()
REAL_DIR = str(REAL_DB.parent)
for sub in ("data", "charts", "reports", "config"):
    (TMP / sub).mkdir()
os.environ["STOCKLENS_DATA_DIR"] = str(TMP / "data")
os.environ["STOCKLENS_CHART_DIR"] = str(TMP / "charts")
os.environ["STOCKLENS_REPORT_DIR"] = str(TMP / "reports")
os.environ["STOCKLENS_SCHWAB_DIR"] = str(TMP / "config")     # never the owner's Schwab login
SCHWAB_FILES = os.path.abspath(os.path.expanduser("~/.config/stock-analyst/schwab"))

_PHASE = {"sealed": False, "selftest_setup": False}


def _under_real(p: str) -> bool:
    p = os.path.abspath(p)
    return p == REAL_DIR or p.startswith(REAL_DIR + os.sep)


def _guard(event, args):
    if not args or _PHASE["selftest_setup"]:          # only while building the pretend ledger
        return
    if event == "open":
        path, mode = args[0], args[1] if len(args) > 1 else "r"
        if isinstance(path, (str, bytes, os.PathLike)) and os.path.abspath(
                os.fsdecode(path)).startswith(SCHWAB_FILES):
            raise PermissionError("live acceptance: the owner's Schwab files are off limits")
        if isinstance(path, (str, bytes, os.PathLike)) and _under_real(os.fsdecode(path)):
            if _PHASE["sealed"]:
                raise PermissionError("live acceptance: real data folder sealed")
            if isinstance(mode, str) and any(c in mode for c in "wax+"):
                raise PermissionError("live acceptance: write to real data refused")
            if isinstance(mode, int) and mode & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND):
                raise PermissionError("live acceptance: write to real data refused")
    elif event == "sqlite3.connect":
        target = os.fsdecode(args[0]) if isinstance(args[0], (str, bytes, os.PathLike)) else ""
        raw = target[5:].split("?")[0] if target.startswith("file:") else target
        if raw and _under_real(raw):
            if _PHASE["sealed"] or not (target.startswith("file:") and "mode=ro" in target):
                raise PermissionError("live acceptance: real ledger only via mode=ro before sealing")
    elif event in ("os.remove", "os.rename", "os.replace", "os.mkdir", "os.chmod", "os.utime", "os.truncate"):
        p = args[0]
        if isinstance(p, (str, bytes, os.PathLike)) and _under_real(os.fsdecode(p)):
            raise PermissionError("live acceptance: real data folder is read-only")


sys.addaudithook(_guard)


def fingerprint(p: pathlib.Path) -> tuple[str, int]:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest(), os.stat(p).st_mtime_ns


def silence():
    """Discard everything the engine prints (fd 1 and 2)."""
    devnull = os.open(os.devnull, os.O_WRONLY)
    saved = os.dup(2)
    os.dup2(devnull, 1)
    os.dup2(devnull, 2)
    import logging
    logging.disable(logging.CRITICAL)
    import warnings
    warnings.simplefilter("ignore")
    return saved


def num(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def close(a, b, tol=0.02) -> bool:
    return num(a) and num(b) and abs(a - b) <= tol


def none_has_note(sec, field) -> bool:
    return sec.get(field) is not None or bool(sec.get("notes") or sec.get("errors"))


def main() -> int:
    if SELFTEST:
        _PHASE["selftest_setup"] = True
        sys.path.insert(0, str(ROOT / "tests"))
        sys.path.insert(0, str(ROOT))
        from fixtures import portfolio_v08 as F
        saved = silence()
        try:
            db = F.build(TMP / "build")
        finally:
            os.dup2(saved, 2)
        REAL_DB.parent.mkdir()
        s, d = sqlite3.connect(db.path), sqlite3.connect(REAL_DB)
        s.backup(d)
        s.close()
        d.close()
        _PHASE["selftest_setup"] = False
    if not REAL_DB.exists():
        say("SETUP", False, "real ledger not found at the given path")
        return 1
    before = fingerprint(REAL_DB)
    copy = TMP / "data" / "portfolio.db"
    src = sqlite3.connect(f"file:{REAL_DB}?mode=ro", uri=True)
    dst = sqlite3.connect(copy)
    src.backup(dst)
    src.close()
    dst.close()
    os.chmod(copy, 0o444)
    _PHASE["sealed"] = True
    say("SETUP", True, "backup-API copy in a temp dir, chmod 0444, real data folder sealed")

    saved_err = silence()
    try:
        return run(copy, before)
    finally:
        os.dup2(saved_err, 2)


def run(copy: pathlib.Path, before) -> int:
    sys.path.insert(0, str(ROOT))
    sys.path.insert(0, str(ROOT / "tests"))
    from stocklens import config
    from stocklens import portfolio_intel as PI
    from stocklens import portfolio_intel_data as D
    from stocklens import portfolio_intel_text as T
    from stocklens import sectors
    from stocklens.portfolio import PortfolioDB
    from test_portfolio_intel_wording import banned_hits, strings

    if not str(config.data_path("PORTFOLIO_DB")).startswith(str(TMP)):
        say("SETUP", False, "data folder not isolated")
        return finish(before)

    class ReadOnlyDB(PortfolioDB):
        def init_schema(self):                       # never write the copy
            return None

        def _connect(self):
            from contextlib import contextmanager

            @contextmanager
            def cm():
                conn = sqlite3.connect(f"file:{self.path}?mode=ro", uri=True)
                conn.row_factory = sqlite3.Row
                try:
                    yield conn
                finally:
                    conn.close()
            return cm()

    db = ReadOnlyDB(copy)
    try:
        if SELFTEST:
            from fixtures import portfolio_v08 as F
            fetch, as_of = F.FixtureFetch(), F.AS_OF
        else:
            fetch, as_of = D.DefaultFetch(), None
        snap = D.build_snapshot(db, as_of=as_of, fetch=fetch, lookback=LOOKBACK)
        p = PI.compose(snap, lookback=LOOKBACK, generated_at_utc=D.now_utc())
        if SELFTEST and "--corrupt" in sys.argv:     # prove the checks can fail
            p["concentration"]["hhi"] *= 1.1
            for r in p["income"]["by_holding"]:
                r["notes"] = [n for n in r.get("notes") or [] if n != PI.ROC_UNKNOWN_NOTE]
            p["performance"]["portfolio"]["dollar_gain"] += 1.0
            p["risk"]["correlation"]["matrix"][0][1] = 0.5
            p["concentration"]["flags"][0]["text"] += " — consider a rebalance"
        text = T.render(p)
    except Exception as exc:  # noqa: BLE001 — type only, never the message
        say("RUN", False, f"composition raised {type(exc).__name__}")
        return finish(before)
    say("RUN", True, f"composed {len([s for s in PI.SECTIONS if p.get(s) is not None])}/{len(PI.SECTIONS)} sections")

    def check(cid, fn):
        try:
            ok, why = fn()
        except Exception as exc:  # noqa: BLE001
            ok, why = False, f"check raised {type(exc).__name__}"
        say(cid, bool(ok), why)

    a, c, inc = p.get("allocation") or {}, p.get("concentration") or {}, p.get("income") or {}
    pf, rk, q = p.get("performance") or {}, p.get("risk") or {}, p.get("quality") or {}
    all_priced = a.get("total_value") is not None
    weights = [r["weight_pct"] for r in a.get("by_holding") or []]

    # ---------------------------------------------------------- allocation
    def a1():
        if not all_priced:
            return True, "not all priced: sums not applicable (see A4)"
        sums = [sum(weights)] + [sum(v for v in (a.get(k) or {}).values() if v is not None)
                                 for k in ("by_asset_type", "by_sector_direct", "by_sector_lookthrough")]
        cats = a.get("by_etf_category") or {}
        if cats:
            sums.append(sum(cats.values()))
        return all(close(s, 100.0) for s in sums), "holding / asset type / ETF category / sector sums = 100 ±0.01"

    def a3():
        labs = set((a.get("by_sector_lookthrough") or {}).keys())
        ok = labs <= set(sectors.CANONICAL) | {sectors.UNCLASSIFIED}
        return ok, "look-through sector labels canonical or Unclassified"

    def a4():
        unpriced = [r for r in a.get("by_holding") or [] if r.get("price") is None]
        if unpriced:
            ok = a.get("total_value") is None and num(a.get("coverage_pct")) and a["coverage_pct"] < 100 and a.get("notes")
            return ok, "unpriced holding: total None, coverage < 100, note present"
        return close(a.get("coverage_pct"), 100.0) and num(a.get("total_value")), "all priced: coverage 100, total present"

    # ------------------------------------------------------- concentration
    def c1():
        if not all_priced:
            return c.get("hhi") is None and bool(c.get("notes")), "unpriced: figures None with note"
        w = sorted(weights, reverse=True)
        hhi = sum((x / 100) ** 2 for x in w)
        ok = (close(c.get("hhi"), hhi, 1e-4) and close(c.get("effective_holdings"), 1 / hhi, 0.01)
              and close(c.get("top3_pct"), sum(w[:3]), 0.01) and close((c.get("largest") or {}).get("weight_pct"), w[0], 0.01)
              and (c.get("lookthrough_hhi") is None or 0 < c["lookthrough_hhi"] <= 1))
        return ok, "largest, top-3, HHI, effective holdings recomputed from weights; look-through HHI in (0,1]"

    def c2():
        th = c.get("thresholds") or {}
        flags = c.get("flags") or []
        strict = all(num(f.get("value")) and f["value"] > f["threshold"] for f in flags)
        metric = {"largest_position_pct": (c.get("largest") or {}).get("weight_pct"), "top3_pct": c.get("top3_pct"),
                  "hhi": c.get("hhi")}
        fired = {f.get("metric") for f in flags}
        complete = all((v is None or v <= th[k]) or k in fired for k, v in metric.items() if k in th)
        factual = not banned_hits(" ".join(f.get("text", "") for f in flags))
        PI.validate_thresholds(th)                   # raises if invalid
        return strict and complete and factual, "flags strictly above threshold, none missing, factual text, thresholds valid"

    # -------------------------------------------------------------- income
    rows = {r["symbol"]: r for r in inc.get("by_holding") or []}

    def i1():
        tr = inc.get("ttm_recorded") or {}
        if tr.get("total") is None:
            return bool(inc.get("notes")), "TTM recorded None with note"
        ok = close(tr["total"], (tr.get("ordinary") or 0) + (tr.get("return_of_capital") or 0) + (tr.get("unknown") or 0))
        ob = snap.get("opening_balance") or {}
        lo = (tr.get("window") or {}).get("from", "")
        if ob.get("present") and ob.get("date") and lo < ob["date"] <= p["as_of"]:
            ok = ok and any(n.startswith("ttm_recorded: the ledger starts with an opening-balance import")
                            for n in inc.get("notes") or [])
        return ok, "TTM recorded = ordinary + ROC + unknown; opening-balance note when in window"

    def i2():
        lo = (inc.get("ttm_recorded") or {}).get("window", {}).get("from")
        series = db.share_series(lo, p["as_of"]) if lo else {}
        txs_all = PI._ledger(snap)[0]
        ok = True
        for h in snap.get("holdings") or []:
            r = rows.get(h["symbol"]) or {}
            if r.get("ttm_market") is None:
                continue
            ds = [x for x in ((h.get("package") or {}).get("dividends") or {}).get("distributions") or []
                  if isinstance(x, dict) and x.get("ex_date") and lo < x["ex_date"] <= p["as_of"]
                  and num(x.get("amount"))]
            # provider amounts are split-adjusted: ledger shares × later split ratios
            expect = sum(x["amount"] * (series.get(h["symbol"]) or {}).get(x["ex_date"], 0.0)
                         * PI.split_factor(txs_all, h["symbol"], x["ex_date"]) for x in ds)
            ok = ok and close(r["ttm_market"], expect, 0.011)
        return ok, "TTM market recomputed from ledger shares (split-adjusted basis) on each ex-date"

    def i3():
        ok = True
        for r in rows.values():
            pt, low, high = r.get("forward_point"), r.get("forward_low"), r.get("forward_high")
            if pt is None:
                ok = ok and bool(r.get("notes"))
                continue
            ok = ok and pt >= 0
            if r.get("variable"):
                ok = ok and num(low) and num(high) and low - 0.01 <= pt <= high + 0.01
        fw = inc.get("forward") or {}
        if fw.get("point") is not None and close(fw.get("coverage_pct"), 100.0):
            ok = ok and close(fw["point"], sum(r.get("forward_point") or 0 for r in rows.values()), 0.05)
        return ok, "forward point >= 0, range brackets point, None has note, total = sum"

    def i4():
        y = inc.get("yield_on_cost_pct") or {}
        vals = [y.get("forward"), y.get("ttm_market")] + [r.get("yoc_forward_pct") for r in rows.values()]
        ok = all(v is None or (num(v) and v >= 0) for v in vals) and none_has_note(inc, "yield_on_cost_pct")
        return ok, "yield on cost finite >= 0 or None with note"

    def i5():
        ok = all((e.get("status") == "announced" and e.get("ex_date") and e.get("source"))
                 or (e.get("status") == "not announced" and not e.get("ex_date"))
                 for e in inc.get("calendar") or [])
        ok = ok and all((e.get("ex_date") or p["as_of"]) >= p["as_of"] for e in inc.get("calendar") or [])
        return ok, "calendar: provider dates on/after as-of, others not announced"

    def i6():
        ok = True
        for h in snap.get("holdings") or []:
            r = rows.get(h["symbol"]) or {}
            if PI._option_income(h) and r.get("last_ex_date"):
                ok = ok and PI.ROC_UNKNOWN_NOTE in (r.get("notes") or [])
        tr = inc.get("ttm_recorded") or {}
        ok = ok and ("return_of_capital" in tr or tr.get("total") is None)
        return ok, "option-income payers carry the frozen ROC note; recorded ROC separate"

    # --------------------------------------------------------- performance
    port, bench, ser = pf.get("portfolio") or {}, pf.get("benchmark") or {}, pf.get("series") or {}

    def f1():
        twr, idx = port.get("twr_pct"), ser.get("portfolio_index") or []
        if twr is None:
            return bool(pf.get("notes") or pf.get("errors")), "TWR None with note"
        ok = idx and close(idx[0], 100.0, 1e-6) and close(idx[-1], 100 * (1 + twr / 100), 0.02)
        ok = ok and len(ser.get("dates") or []) == len(idx)
        return ok, "TWR consistent with growth-of-100 series"

    def f2():
        t, idx = bench.get("twr_pct"), ser.get("benchmark_index") or []
        if t is None:
            return bool(pf.get("notes") or pf.get("errors")), "benchmark None with note"
        ok = close(idx[-1], 100 * (1 + t / 100), 0.02) and num(bench.get("same_flows_value"))
        ok = ok and close(pf.get("difference_pct_points"), port["twr_pct"] - t, 0.011) if port.get("twr_pct") is not None else ok
        return ok, "SPY TWR consistent with series; same-flows value present; difference consistent"

    def f3():
        ob = snap.get("opening_balance") or {}
        if not ob.get("present"):
            return not pf.get("history_limited"), "no opening balance: not history-limited"
        first = (pf.get("limitations") or [""])[0]
        ok = pf.get("history_limited") is True and first.startswith("Performance starts on the opening-balance date")
        ok = ok and (p.get("limitations") or [""])[0] == first
        return ok, "history_limited; frozen opening-balance text listed first"

    def f4():
        dg = port.get("dollar_gain")
        prices = {h["symbol"]: h.get("price") for h in snap.get("holdings") or []}
        pos = db.positions(prices, annualize_income=False)
        tot = db.totals()
        if any(v.get("market_value") is None for v in pos.values()):
            return dg is None, "unpriced: dollar gain None"
        route = (sum(v["market_value"] for v in pos.values()) + tot.get("realized_pnl", 0.0)
                 + tot.get("dividends_total", 0.0) + tot.get("roc_total", 0.0) - tot.get("invested"))
        return close(dg, route, 0.01), "dollar gain equals the /api/portfolio total P&L formula"

    # ---------------------------------------------------------------- risk
    def r1():
        if rk.get("volatility_annual_pct") is None:
            return bool(rk.get("notes") or rk.get("errors")), "risk None with note"
        dd = rk.get("max_drawdown") or {}
        ok = rk["volatility_annual_pct"] >= 0 and num(rk.get("beta_vs_spy"))
        ok = ok and num(dd.get("pct")) and dd["pct"] <= 0 and (dd.get("peak") or "") <= (dd.get("trough") or "")
        for k, pat in (("worst_month", r"^\d{4}-\d{2}$"), ("worst_quarter", r"^\d{4}-Q[1-4]$")):
            w = rk.get(k) or {}
            ok = ok and (w.get("return_pct") is None or (num(w["return_pct"]) and re.match(pat, w.get("period", ""))))
        return ok, "volatility >= 0, beta finite, drawdown <= 0 with ordered dates, periods well-formed"

    def r2():
        cr = rk.get("correlation") or {}
        m, n = cr.get("matrix") or [], len(cr.get("symbols") or [])
        ok = len(m) == n and all(len(row) == n for row in m)
        for i in range(n):
            ok = ok and close(m[i][i], 1.0, 1e-9)
            for j in range(n):
                ok = ok and (m[i][j] == m[j][i]) and (m[i][j] is None or -1 - 1e-9 <= m[i][j] <= 1 + 1e-9)
        return ok, "correlation symmetric, diagonal 1, values in [-1, 1] or None"

    def r3():
        held = {h["symbol"] for h in snap.get("holdings") or []}
        inc_ = set((rk.get("weights") or {}).keys())
        exc = {e["symbol"] for e in rk.get("excluded") or [] if e.get("reason")}
        ok = (inc_ | exc == held and not (inc_ & exc)) if rk.get("weights") else True
        ok = ok and (not exc or bool(rk.get("notes")))
        if rk.get("weights"):
            ok = ok and close(sum(rk["weights"].values()), 1.0, 1e-5)       # fractions
        return ok, "included + excluded = holdings, exclusions have reasons, weights renormalized"

    # ------------------------------------------------------------- quality
    def q1():
        hs = q.get("holdings") or []
        ok = q.get("weighted_score") is None or 0 <= q["weighted_score"] <= 100
        ok = ok and (q.get("coverage_pct") is None or 0 <= q["coverage_pct"] <= 100.01)
        covs = [v.get("coverage_pct") or 0 for v in (q.get("by_methodology") or {}).values()]
        ok = ok and (q.get("coverage_pct") is None or close(sum(covs), q["coverage_pct"], 0.02))
        ok = ok and all(h.get("score") is not None or h.get("reason") for h in hs)
        return ok, "score in [0,100], coverage = sum by methodology, unscored rows have reasons"

    def q2():
        types = {h["symbol"]: h.get("quote_type") for h in snap.get("holdings") or []}
        allowed = re.compile(r"^(burning cash|debt rising|negative FCF ×\d+)$")
        ok = all(types.get(d["symbol"]) == "equity" and d.get("flags")
                 and all(allowed.match(f) for f in d["flags"]) for d in q.get("distress") or [])
        return ok, "distress lists equities only, with the company page's flag wording"

    # --------------------------------------------------------------- rules
    def p1():
        hits = [h for _, s in strings(p) for h in banned_hits(s)] + banned_hits(text)
        return not hits, "banned-phrase scan of payload strings and text report"

    def p2():
        ok = True
        for name in PI.SECTIONS:
            sec = p.get(name)
            if sec is None:
                ok = ok and bool(p.get("errors") or p.get("notes"))
                continue
            nones = [k for k, v in sec.items() if v is None and k not in ("errors", "notes")]
            ok = ok and (not nones or bool(sec.get("notes") or sec.get("errors")))
        return ok, "every None field sits in a section with a note or error"

    def p3():
        ok = all(p.get(s) is None or (p[s].get("as_of") and p[s].get("sources")) for s in PI.SECTIONS)
        ok = ok and all(r.get("price") is None or r.get("price_time_utc") for r in a.get("by_holding") or [])
        return ok, "every section has as_of + sources; prices carry a quote time"

    for cid, fn in (("A1", a1), ("A3", a3), ("A4", a4), ("C1", c1), ("C2", c2), ("I1", i1), ("I2", i2),
                    ("I3", i3), ("I4", i4), ("I5", i5), ("I6", i6), ("F1", f1), ("F2", f2), ("F3", f3),
                    ("F4", f4), ("R1", r1), ("R2", r2), ("R3", r3), ("Q1", q1), ("Q2", q2),
                    ("P1", p1), ("P2", p2), ("P3", p3)):
        check(cid, fn)
    return finish(before)


def finish(before) -> int:
    try:
        _PHASE["sealed"] = False
        after = fingerprint(REAL_DB)
    finally:
        _PHASE["sealed"] = True
    say("SAFE", after == before, "real ledger SHA-256 and mtime unchanged")
    passed = sum(ok for _, ok, _ in LINES)
    _OUT.write(f"summary: {passed}/{len(LINES)} PASS\n")
    return 0 if passed == len(LINES) else 1


if __name__ == "__main__":
    raise SystemExit(main())
