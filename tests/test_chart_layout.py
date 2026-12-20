"""Chart layout on phones: panes by proportion (no empty rows), short title,
legend below the plot, merged S/R zones with spread margin labels, and the
touch/narrow client config."""
import json
import os
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from stocklens import charts


def _df(n=130, seed=1):
    idx = pd.bdate_range("2026-01-01", periods=n)
    rng = np.random.default_rng(seed)
    c = 100 + np.cumsum(rng.normal(0, 1.2, n))
    return pd.DataFrame({"open": c + rng.normal(0, .3, n), "close": c, "high": c + 1.2,
                         "low": c - 1.2, "volume": rng.integers(100_000, 1_000_000, n)}, index=idx)


def test_pane_heights_by_proportion():
    assert charts.pane_heights(0) == [1.0]
    assert charts.pane_heights(1) == [0.8, 0.2]                       # volume only
    assert charts.pane_heights(2) == [0.6, 0.2, 0.2]                  # RSI + volume
    h3 = charts.pane_heights(3)
    assert h3[0] == pytest.approx(0.55) and sum(h3) == pytest.approx(1.0)


def test_volume_is_not_an_empty_pane_row():
    """The dashboard sends panes=volume,rsi: that must be price/RSI/volume,
    not price/<empty volume row>/RSI/volume."""
    fig = charts.build_chart(_df(), {"symbol": "TEST", "timeframe": "1d"},
                             overlays=["sma20"], panes=["volume", "rsi"], volume=True)
    axes = sorted(k for k in fig.layout.to_plotly_json() if k.startswith("yaxis"))
    assert axes == ["yaxis", "yaxis2", "yaxis3"]
    used = {t.yaxis for t in fig.data}
    assert used == {"y", "y2", "y3"}                                 # every row has data
    vol = next(t for t in fig.data if t.name == "Volume")
    assert vol.yaxis == "y3"                                          # volume at the bottom
    top = fig.layout.yaxis.domain
    assert (top[1] - top[0]) > 0.55                                   # price ~60%


def test_volume_toggle_off_and_unknown_panes_ignored():
    fig = charts.build_chart(_df(), {"symbol": "T", "timeframe": "1d"}, overlays=[],
                             panes=["rsi", "bogus"], volume=False)
    assert not any(t.name == "Volume" for t in fig.data)
    assert sorted(k for k in fig.layout.to_plotly_json() if k.startswith("yaxis")) == ["yaxis", "yaxis2"]


def test_short_title_and_legend_below_plot():
    fig = charts.build_chart(_df(), {"symbol": "LUNR", "timeframe": "1d"}, overlays=["sma20", "bb"],
                             panes=["rsi"], volume=True)
    assert fig.layout.title.text == "LUNR · 1d"
    lg = fig.layout.legend
    assert lg.orientation == "h" and lg.y < 0 and lg.yanchor == "top"


def test_merge_levels_within_3pct_into_zones():
    z = charts.merge_levels([
        {"price": 100.0, "touches": 2, "kind": "support"},
        {"price": 102.5, "touches": 3, "kind": "support"},       # within 3% -> same zone
        {"price": 110.0, "touches": 1, "kind": "resistance"},
        {"price": 111.0, "touches": 4, "kind": "support"},       # mixed kinds
    ])
    assert [(x["low"], x["high"], x["touches"], x["kind"]) for x in z] == [
        (100.0, 102.5, 5, "support"), (110.0, 111.0, 5, "support/resistance")]
    assert z[0]["label"] == "S 100.00–102.50 ×5" and z[1]["label"].startswith("S/R ")


def test_spread_labels_never_closer_than_gap():
    ys = [10.0, 10.1, 10.2, 15.0]
    out = charts.spread_labels(ys, 1.0)
    s = sorted(out)
    assert all(b - a >= 1.0 - 1e-9 for a, b in zip(s, s[1:]))
    assert out[3] >= 14.0                                        # far label barely moves


def test_sr_labels_in_right_margin_not_over_candles():
    fig = charts.build_chart(_df(), {"symbol": "T", "timeframe": "1d"}, overlays=[], panes=[],
                             volume=True)
    anns = list(fig.layout.annotations)
    assert anns, "expected S/R labels"
    for a in anns:
        assert a.xref == "paper" and a.x >= 1.0 and a.xanchor == "left"
    ys = sorted(a.y for a in anns)
    df = _df()
    gap = (df["high"].max() - df["low"].min()) * 0.045
    assert all(b - a >= gap - 1e-6 for a, b in zip(ys, ys[1:]))
    assert fig.layout.margin.r >= 80


def _node():
    return os.environ.get("STOCKLENS_NODE") or shutil.which("node")


def _pick(js, name):
    i = js.index(f"function {name}(")
    return js[i:js.index("\n}\n", i) + 2]


@pytest.mark.skipif(not _node(), reason="no JS runtime (set STOCKLENS_NODE or put node on PATH)")
def test_client_touch_static_until_tap_and_narrow_margins(tmp_path):
    js = (Path(__file__).resolve().parent.parent / "web" / "static" / "app.js").read_text()
    script = tmp_path / "c.js"
    script.write_text(_pick(js, "chartPlotArgs") + r"""
const fig = { data: [], layout: { margin: { l: 44, r: 96, t: 40, b: 72 }, title: { text: 'X · 1d' } } };
const r = (w, t, i) => { const a = chartPlotArgs(fig, w, t, i); return [a.config.staticPlot, a.layout.dragmode, a.config.scrollZoom, a.layout.margin.l, a.layout.margin.r]; };
console.log(JSON.stringify({ phone_static: r(412, true, false), phone_live: r(412, true, true),
  landscape_static: r(915, true, false), desktop: r(1280, false, false) }));
""")
    out = json.loads(subprocess.run([_node(), str(script)], capture_output=True, text=True,
                                    check=True).stdout.strip().splitlines()[-1])
    assert out["phone_static"] == [True, False, False, 34, 86]      # swipe scrolls the page
    assert out["phone_live"] == [False, "pan", True, 34, 86]         # after the tap
    assert out["landscape_static"][:2] == [True, False] and out["landscape_static"][3] == 44
    assert out["desktop"] == [False, "zoom", False, 44, 96]


def test_volume_listed_in_legend():
    fig = charts.build_chart(_df(), {"symbol": "T", "timeframe": "1d"}, overlays=["sma20"],
                             panes=["volume", "rsi"], volume=True)
    vol = next(t for t in fig.data if t.name == "Volume")
    assert vol.showlegend is True
