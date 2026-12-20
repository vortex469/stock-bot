"""#/intel view (v0.8 §5.3; D3, D5-adjacent, P1 view scan) in the node harness.

The view code is the block between "INTEL VIEW START" and "INTEL VIEW END"
in web/static/app.js, run against a small fake DOM with the composer's
payload for the §4 fixture.
"""
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from fixtures import portfolio_v08 as F
from stocklens import portfolio_intel as PI

STATIC = Path(__file__).resolve().parent.parent / "web" / "static"
APP = (STATIC / "app.js").read_text()


def _node():
    return os.environ.get("STOCKLENS_NODE") or shutil.which("node")


needs_node = pytest.mark.skipif(not _node(), reason="no JS runtime (set STOCKLENS_NODE)")


def view_source() -> str:
    head = APP.index("VIEW: Portfolio Intelligence (v0.8 §5.3) — INTEL VIEW START")
    i = APP.rindex("/* ===", 0, head)            # from the block's opening comment
    return APP[i:APP.index("/* INTEL VIEW END */", i)]


def _fn(name):
    i = APP.index(f"function {name}(")
    return APP[i:APP.index("\n}\n", i) + 3]


_HELPERS = ["fmtNum", "fmtSigned", "fmtPct", "fmtUsd", "fmtUsdSigned", "clsPnl", "fmtUtc", "el",
            "stat", "table", "chip", "spinner", "selectEl", "opSvg", "opSvgText"]

_DOM = r"""
let nodes = 0;
function mk(tag, ns){ nodes++; const n={nodeType:1,tag,ns:ns||null,children:[],attrs:{},_l:{},className:'',dataset:{},style:'',
  classList:{_n:null,toggle(c,on){ const s=new Set((n.className||'').split(' ').filter(Boolean)); if(on===undefined) on=!s.has(c); on?s.add(c):s.delete(c); n.className=[...s].join(' ');},
             contains(c){ return (n.className||'').split(' ').includes(c);}},
  appendChild(c){ this.children.push(c); c.parentElement=this; return c; },
  setAttribute(k,v){ if(k==='class') this.className=v; else this.attrs[k]=String(v); },
  getAttribute(k){ return this.attrs[k]; },
  addEventListener(e,f){ this._l[e]=f; }, click(){ if(this._l.click) this._l.click({target:this}); },
  set innerHTML(v){ this.children=[]; }, get innerHTML(){ return ''; },
  set textContent(v){ this.children=[{nodeType:3,text:String(v)}]; },
  get textContent(){ return text(this); } };
  return n; }
function text(n){ if(n.nodeType===3) return n.text; return (n.children||[]).map(text).join(' '); }
function all(n, pred, out){ out=out||[]; if(n.nodeType===1 && pred(n)) out.push(n); (n.children||[]).forEach(c=>all(c,pred,out)); return out; }
const hasCls = (c) => (n) => (' '+(n.className||'')+' ').includes(' '+c+' ');
var document = { createElement: (t)=>mk(t), createElementNS: (ns,t)=>mk(t,ns), createTextNode: (t)=>({nodeType:3,text:String(t)}) };
var location = { hash: '' };
var VIEWS = {};
const OP_NS = 'http://www.w3.org/2000/svg';
const fmtInt = (v) => fmtNum(v, 0);
"""


def run_view(tmp_path, payload, body):
    script = tmp_path / "intel.js"
    script.write_text(_DOM + "\n".join(_fn(n) for n in _HELPERS) + view_source()
                      + f"\nconst P = {json.dumps(payload)};\n" + body)
    res = subprocess.run([_node(), str(script)], capture_output=True, text=True)
    assert res.returncode == 0, res.stderr[-3000:]
    return json.loads(res.stdout.strip().splitlines()[-1])


def payload_for(tmp_path, **fetch_kw):
    db = F.build(tmp_path / "ledger")
    out = PI.compose(F.hand_snapshot(db, fetch=F.FixtureFetch(**fetch_kw)), lookback="1y",
                     generated_at_utc="2026-06-30T21:00:00+00:00")
    out["package_cache_age_seconds"] = {"FXA": 120, "FXE1": 300}
    return json.loads(json.dumps(out))


PAINT = r"""
const host = mk('div'); paintIntel(host, P, { look: false });
const panels = all(host, (n) => n.dataset && n.dataset.panel).map((n) => n.dataset.panel);
const banner = all(host, hasCls('intel-banner'))[0];
const tiles = {}; all(host, hasCls('stat')).forEach((t) => {
  const lab = text(t.children[0]); if (!(lab in tiles)) tiles[lab] = text(t.children[1]); });
const svgs = all(host, (n) => n.tag === 'svg');
const details = all(host, (n) => n.tag === 'details').map((d) => text(d.children[0]));
const flags = all(host, hasCls('intel-flag')).map(text);
const tileTitles = all(host, hasCls('stat')).map((t) => t.attrs.title || '');
"""


@needs_node
def test_paints_all_panels_with_banner(tmp_path):
    out = run_view(tmp_path, payload_for(tmp_path), PAINT + r"""
console.log(JSON.stringify({ panels, banner: banner ? all(banner, hasCls('intel-banner-item')).map(text) : null,
  tiles, svgNs: svgs.map((s) => s.ns), details, flags, tileTitles }));
""")
    assert out["panels"] == ["allocation", "look-through stocks", "concentration", "income",
                             "performance", "risk", "quality"]
    assert out["banner"][0].startswith("Performance starts on the opening-balance date 2026-01-02")
    assert any("lower bounds" in b for b in out["banner"])
    assert out["tiles"]["Total value"] == "$19,660.00"
    assert out["tiles"]["Largest position"] == "45.3%"
    assert out["tiles"]["Forward estimate"] == "$5,600.00"
    assert out["tiles"]["Time-weighted return"] == "+25.06%"
    assert out["tiles"]["Weighted score"] == "65.0"
    assert out["svgNs"] and set(out["svgNs"]) == {"http://www.w3.org/2000/svg"}
    assert any(d.startswith("Correlation matrix (4 holdings") for d in out["details"])
    assert "⚑ Largest position 45.3% is above the 20% threshold" in out["flags"]
    assert all(t.startswith("as of 2026-06-30") for t in out["tileTitles"])


@needs_node
def test_none_renders_dash_with_note_never_zero(tmp_path):
    out = run_view(tmp_path, payload_for(tmp_path, missing_quotes={"FXB"}), PAINT + r"""
const totalTile = all(host, hasCls('stat')).find((t) => text(t.children[0]) === 'Total value');
console.log(JSON.stringify({ tiles, sub: text(totalTile.children[2]),
  conc: tiles['HHI'], dollar: tiles['Dollar gain'] }));
""")
    assert out["tiles"]["Total value"] == "—" and out["sub"] == "partial: see note"
    assert out["conc"] == "—" and out["dollar"] == "—"
    assert "$0.00" not in (out["tiles"]["Total value"], out["conc"], out["dollar"])


@needs_node
def test_direct_lookthrough_toggle(tmp_path):
    out = run_view(tmp_path, payload_for(tmp_path), PAINT + r"""
const alloc = all(host, (n) => n.dataset && n.dataset.panel === 'allocation')[0];
const label = () => { const svg = all(alloc, (n) => n.tag === 'svg')[2]; return svg.attrs['aria-label']; };
const before = label();
const chips = all(alloc, hasCls('chip'));
chips[1].click();
const after = label();
console.log(JSON.stringify({ before, after, active: chips.map((c) => c.className) }));
""")
    assert "ETF: Large Value" in out["before"] and "Unclassified" not in out["before"]
    assert "Unclassified" in out["after"] and "Technology 29.20%" in out["after"]
    assert out["active"] == ["chip", "chip active"]


@needs_node
def test_tap_shows_source(tmp_path):
    out = run_view(tmp_path, payload_for(tmp_path), PAINT + r"""
const t = all(host, hasCls('stat'))[0]; const tip = all(t, hasCls('intel-src'))[0];
const b = tip.className; t.click();
console.log(JSON.stringify({ b, a: tip.className, txt: text(tip) }));
""")
    assert out["b"] == "intel-src" and out["a"] == "intel-src show"
    assert out["txt"].startswith("as of 2026-06-30 · source:")


@needs_node
def test_empty_portfolio(tmp_path):
    p = {"as_of": "2026-06-30", "generated_at_utc": None, "holdings_count": 0, "benchmark": "SPY",
         "allocation": None, "concentration": None, "income": None, "performance": None,
         "risk": None, "quality": None, "limitations": [], "errors": [],
         "notes": ["No holdings in the portfolio"]}
    out = run_view(tmp_path, p, r"""
const host = mk('div'); paintIntel(host, P);
console.log(JSON.stringify({ t: text(host) }));
""")
    assert "No holdings in the portfolio." in out["t"]


def test_view_registered_in_nav_and_more_sheet():
    assert "['intel', '🧭', 'Intelligence']," in APP
    nav_primary = re.search(r"const NAV_PRIMARY = \[(.*?)\];", APP).group(1)
    assert "'intel'" not in nav_primary                 # phones: reached via the More sheet
    assert "VIEWS.intel = {" in view_source()


def test_view_has_no_plotly_and_no_trade_language():
    from test_portfolio_intel_wording import banned_hits
    src = view_source()
    assert not re.search(r"Plotly\.|window\.Plotly|plotly", src)   # no Plotly calls
    assert banned_hits(src) == []


def test_view_uses_only_the_intelligence_api():
    src = view_source()
    assert re.findall(r"api\('([^'?]+)", src) == ["/portfolio/intelligence"]


# ---- owner browser review (A-2026-12-20-2) ---------------------------------- #
TABLES = r"""
const panel = (name) => all(host, (n) => n.dataset && n.dataset.panel === name)[0];
const tablesIn = (p) => all(p, (n) => n.tag === 'table').map((tb) => ({
  head: all(tb, (n) => n.tag === 'th').map(text),
  rows: all(tb, (n) => n.tag === 'tr').slice(1).map((tr) => tr.children.map(text)) }));
"""


@needs_node
def test_nested_funds_shown_as_their_own_group(tmp_path):
    p = payload_for(tmp_path)
    p["allocation"]["lookthrough"]["stocks"].insert(0, {
        "symbol": "TSLY", "name": "YieldMax TSLA Option Income Strategy ETF", "kind": "fund",
        "note": "nested fund, not looked through", "effective_value": 900.0,
        "effective_pct": 4.58, "direct_pct": 0.0,
        "via": [{"etf": "FXE2", "pct_of_portfolio": 4.58}], "overlap": False})
    out = run_view(tmp_path, p, PAINT + TABLES + r"""
const lt = panel('look-through stocks');
const groups = all(lt, (n) => n.dataset && n.dataset.group).map(text);
console.log(JSON.stringify({ tables: tablesIn(lt), groups, t: text(lt) }));
""")
    stocks, funds = out["tables"]
    assert stocks["head"][0] == "Symbol" and all(r[0] != "TSLY" for r in stocks["rows"])
    assert funds["head"] == ["Symbol", "Name", "Type", "% of portfolio", "Via", "Note"]
    assert funds["rows"] == [["TSLY", "YieldMax TSLA Option Income Strategy ETF", "fund",
                              "4.58%", "FXE2 4.58%", "nested fund, not looked through"]]
    assert out["groups"] == ["Nested funds (not looked through)"]
    assert "Fund value beyond disclosed holdings:" in out["t"] and "% of portfolio" in out["t"]


@needs_node
def test_risk_window_states_its_limiting_holding(tmp_path):
    p = payload_for(tmp_path)
    p["risk"]["window"].update(start="2024-01-17", limited_by=["YMAX"])
    out = run_view(tmp_path, p, PAINT + r"""
const w = all(host, (n) => n.dataset && n.dataset.role === 'risk-window').map(text);
console.log(JSON.stringify({ w }));
""")
    assert out["w"] and out["w"][0].endswith("window starts 2024-01-17: limited by YMAX history")


@needs_node
def test_yield_on_cost_tile_shows_coverage_and_exclusions(tmp_path):
    p = payload_for(tmp_path)
    p["income"]["yield_on_cost_pct"].update(
        coverage_pct={"forward": 62.5, "ttm_market": 100.0},
        excluded={"forward": [{"symbol": "YMAX", "reason": "no distribution in market data for more "
                                              "than 1.5 payment intervals (possible data lag or pause)"}],
                  "ttm_market": []})
    out = run_view(tmp_path, p, PAINT + r"""
const t = all(host, hasCls('stat')).find((x) => text(x.children[0]) === 'Yield on cost');
console.log(JSON.stringify({ sub: text(t.children[2]) }));
""")
    assert "coverage 62.50% of cost" not in out["sub"]           # one decimal, like other coverage
    assert "coverage 62.5% of cost" in out["sub"]
    assert ("excluded: YMAX (no distribution in market data for more than 1.5 payment "
            "intervals (possible data lag or pause))") in out["sub"]


@needs_node
def test_ttm_market_tile_states_counts_from(tmp_path):
    out = run_view(tmp_path, payload_for(tmp_path), PAINT + r"""
const t = all(host, hasCls('stat')).find((x) => text(x.children[0]) === 'TTM from market data');
console.log(JSON.stringify({ sub: text(t.children[2]) }));
""")
    assert out["sub"] == "coverage 100.0% · only ex-dates on/after the opening date 2026-01-02 count"


@needs_node
def test_range_without_bounds_is_a_single_dash(tmp_path):
    p = payload_for(tmp_path)
    for r in p["income"]["by_holding"]:
        if r["symbol"] == "FXE2":
            r.update(variable=True, forward_point=None, forward_low=None, forward_high=None)
    out = run_view(tmp_path, p, PAINT + TABLES + r"""
const inc = tablesIn(panel('income')).find((t) => t.head.includes('Range'));
const i = inc.head.indexOf('Range');
console.log(JSON.stringify({ r: inc.rows.map((row) => [row[0], row[i]]) }));
""")
    rng = dict(out["r"])
    assert rng["FXE2"] == "—"
    assert all("— – —" not in v for v in rng.values())


@needs_node
def test_zero_percent_bar_rows_hidden(tmp_path):
    p = payload_for(tmp_path)
    assert p["allocation"]["by_asset_type"]["unknown"] == 0.0
    out = run_view(tmp_path, p, PAINT + r"""
const alloc = all(host, (n) => n.dataset && n.dataset.panel === 'allocation')[0];
const asvgs = all(alloc, (n) => n.tag === 'svg').map((s) => s.attrs['aria-label']);
console.log(JSON.stringify({ types: asvgs[1] }));
""")
    assert "unknown" not in out["types"]
    assert out["types"].startswith("bars: ") and "etf" in out["types"]


@needs_node
def test_bar_labels_wrap_and_are_never_truncated(tmp_path):
    p = payload_for(tmp_path)
    p["allocation"]["by_sector_direct"] = {"Communication Services": 40.0,
                                          "ETF: Derivative Income": 60.0}
    out = run_view(tmp_path, p, PAINT + r"""
const alloc = all(host, (n) => n.dataset && n.dataset.panel === 'allocation')[0];
const svg = all(alloc, (n) => n.tag === 'svg')[2];
const labels = all(svg, hasCls('intel-bar-label')).map((t) => all(t, (n) => n.tag === 'tspan').map(text));
const titles = all(svg, (n) => n.tag === 'title').map(text);
console.log(JSON.stringify({ labels, titles, all: text(svg) }));
""")
    assert out["labels"] == [["Communication", "Services"], ["ETF: Derivative", "Income"]]
    assert out["titles"] == ["Communication Services 40.00%", "ETF: Derivative Income 60.00%"]
    assert "…" not in out["all"]


@needs_node
def test_income_notes_column_wraps(tmp_path):
    out = run_view(tmp_path, payload_for(tmp_path), PAINT + r"""
const inc = all(host, (n) => n.dataset && n.dataset.panel === 'income')[0];
const wraps = all(inc, hasCls('intel-wrap')).map(text);
console.log(JSON.stringify({ wraps }));
""")
    assert any("variable payer" in w for w in out["wraps"])
    css = (STATIC / "style.css").read_text()
    assert re.search(r"\.intel-wrap \{[^}]*white-space: normal", css)


@needs_node
def test_range_with_equal_bounds_shows_one_value(tmp_path):
    p = payload_for(tmp_path)
    for r in p["income"]["by_holding"]:
        if r["symbol"] == "FXE2":
            r.update(variable=True, forward_low=5200.0, forward_high=5200.0)
    p["income"]["forward"].update(low=5600.0, high=5600.0)
    out = run_view(tmp_path, p, PAINT + TABLES + r"""
const inc = tablesIn(panel('income')).find((t) => t.head.includes('Range'));
const i = inc.head.indexOf('Range');
const fw = all(host, hasCls('stat')).find((x) => text(x.children[0]) === 'Forward estimate');
console.log(JSON.stringify({ r: inc.rows.map((row) => [row[0], row[i]]), fw: text(fw.children[2]) }));
""")
    assert dict(out["r"])["FXE2"] == "$5,200.00"
    assert out["fw"].startswith("range $5,600.00 · coverage")
