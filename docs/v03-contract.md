# StockLens v0.3 — Advanced Technical Analysis: Implementation Contract

This document is the single source of truth for the v0.3 build. Every module,
agent, and integration point conforms to it. **Determinism first:** all
calculations are pure pandas/numpy functions — no randomness, no network
inside calculation functions, no LLM involvement. Identical inputs produce
identical outputs, including tie-breaks (documented per function).

## Global rules (apply to every module)

1. **Reuse, don't duplicate.** `stocklens/indicators.py` already provides
   `sma`, `ema`, `rsi`, `macd`, `stochastic`, `stochastic_rsi`, `vwap`, `atr`,
   `bollinger`, `relative_volume`, `normalize_columns`. Import from there.
2. **DataFrame contract.** Input frames have columns `open, high, low, close,
   volume` (lowercase), a UTC `DatetimeIndex`, auto-adjusted prices
   (`data.fetch_history` guarantees this). Use `indicators.normalize_columns`
   defensively at entry points.
3. **pandas 3.1.2 / numpy 2.5.5.** Copy-on-Write default: never mutate a
   caller's frame in place (`df = df.copy()` first if needed). No `df.append`,
   no `np.float_`/`np.int0`, no `Timestamp.utcnow()`. Use `pd.concat`.
4. **Classification labels.** Every returned dict carries
   `"classification"`:
   - `"measured"` — computed directly from price/volume data (profiles, RVOL,
     VWAP values, levels, returns);
   - `"interpreted"` — a technical reading derived by documented deterministic
     rules (regime, score, breakout events, divergence calls); the rules are
     stated in the docstring and echoed in the payload;
   - `"hypothetical"` — projections that are NOT predictions (Fibonacci
     extension targets, scenario levels, projected values).
   Each payload also carries `"as_of_utc"` (ISO, from the data's last bar or
   `fetched_at_utc`).
5. **Degradation, never fabrication.** Insufficient data → documented empty
   result (empty list/dict plus a `"note"` key), never an invented number and
   never an exception for valid-but-short input. Invalid arguments
   (n < 1, unknown direction) → `ValueError`.
6. **No look-ahead.** Any function that evaluates a signal at bar *t* may only
   use rows `<= t`. Pivot-based detection must only use pivots that are
   *confirmed* by the end of the evaluated window. Validation harnesses must
   call the production functions on truncated frames `df.iloc[:t+1]`.
7. **Tests.** Offline only (no network marks). Synthetic frames built
   deterministically (linspace/arange/constant + explicit perturbations — no
   unseeded RNG). Spot-check at least one hand-computable value per function.
   Cover: happy path, empty df, 1–2 bar df, zero-volume, flat-price. Run from
   project root: `.venv/bin/python -m pytest tests/ -q` (baseline: 158 passed,
   8 deselected).
8. **File ownership.** An agent writes ONLY its assigned
   `stocklens/<mod>.py` + `tests/test_<mod>.py`. Everything else is read-only.

## Module specs

### A. `stocklens/volume.py` (Agent A)

```python
def volume_profile(df, bins=50, value_area_pct=0.70) -> dict
```
Equal-width price bins between `min(low)` and `max(high)` of the frame. Each
bar contributes its FULL volume to the bin containing its typical price
`(h+l+c)/3` (no interpolation — documented, deterministic). Returns:
```python
{"poc_price": float,            # mid-price of max-volume bin
 "poc_volume": float, "vah": float, "val": float,   # value-area high/low
 "bins": [{"price_low","price_high","volume","share"}],  # low→high
 "total_volume": float, "classification": "measured",
 "as_of_utc": str, "note": str}   # note explains method + limitations
```
Value area: expand from the POC bin, repeatedly adding the adjacent bin
(high-side or low-side) with greater volume, until covered volume ≥
`value_area_pct` × total. Ties (equal adjacent volume): prefer the side whose
bin is closer in price to the POC; still tied → high side. `VAH`/`VAL` are the
outer edges of the covered range.

```python
def relative_volume_analysis(df, n=20, surge=2.0, dry=0.5) -> dict
```
Wraps `indicators.relative_volume(volume, n)`. Returns `{"current": float|None,
"average_20": float|None, "max_lookback": float|None, "surges": int,
"dry_ups": int, "surge_threshold": surge, "dry_threshold": dry,
"classification": "measured", "as_of_utc": str}`. `current` = last non-NaN
RVOL; surges = count of bars with RVOL ≥ surge in the frame; dry_ups = count
with 0 < RVOL ≤ dry.

```python
def volume_confirmation(df, direction, rvol_n=20, rvol_min=1.2, move_bars=5) -> dict
```
Did recent volume confirm the direction of the move? Takes the last `move_bars`
bars; computes net price change (`close[-1]` vs `close[-1-move_bars]`) and the
mean RVOL over those bars. Returns `{"direction": str, "move_pct": float,
"mean_rvol": float|None, "rvol_min": rvol_min, "confirmed": bool,
"note": str, "classification": "interpreted", "as_of_utc": str}`.
`confirmed` = sign(move) matches `direction` AND mean_rvol ≥ rvol_min.
Flat/insufficient data → `confirmed: False` + note.

### B. `stocklens/vwap.py` + `stocklens/fibonacci.py` (Agent B)

```python
# vwap.py
def vwap_anchored(df, anchor_ts) -> pd.Series
```
Single-session VWAP from the first bar with `index >= anchor_ts` to the end:
`tp=(h+l+c)/3`, `cumsum(tp*vol)/cumsum(vol)` from the anchor. Bars before the
anchor → NaN. Zero cumulative volume → NaN. Reuses the math convention of
`indicators.vwap` (do not modify that function).

```python
def vwap_analysis(df, anchors=None, lookback=120) -> dict
```
- Session VWAP via `indicators.vwap(df, anchor="D")`: last value, close-vs-VWAP
  distance in %, bars-above/below-vwap counts in the last 20.
- Anchored VWAPs: default anchors = series start + the lowest pivot low in the
  last `lookback` bars (window 5, pivot-confirmed). Each anchor: its timestamp,
  current VWAP value, close distance %.
Returns `{"session": {...}, "anchored": [{"anchor_ts","vwap","distance_pct"}],
"classification": "measured", "as_of_utc": str}`.

```python
# fibonacci.py
def find_swings(df, window=5) -> list[dict]
```
Pivot highs/lows (highest high / lowest low within ±`window` bars), only
pivots CONFIRMED by the last `window` bars of the frame are excluded (no
look-ahead). Returns `[{"kind": "high"|"low", "idx": int, "ts": pd.Timestamp,
"price": float}]` sorted by ts.

```python
def fib_retracements(swing_high: float, swing_low: float) -> dict
def fib_extensions(swing_high: float, swing_low: float, direction: str) -> dict
```
Retracement levels (of the swing range, from the extremes toward the swing
start): 0.236, 0.382, 0.5, 0.618, 0.786 — each `{"level": float, "price":
float}`. Uptrend swing (low→high): retracement prices = high − ratio×(high−low).
Downtrend: low + ratio×(high−low). Extensions (projection targets from the
swing, used after a breakout): 1.272, 1.618, 2.618 measured from the swing
start in the trend direction: uptrend → high + (ratio−1)×(high−low) etc.
Returns `{"levels": [...], "classification": "hypothetical", "note": "reference
levels, not predictions"}`. `swing_high <= swing_low` → ValueError.

```python
def fib_analysis(df, lookback=120, window=5) -> dict
```
Auto-detects the dominant swing: the most recent confirmed pivot high/low pair
bracketing the latest close (latest confirmed high above-or-equal candidate and
latest confirmed low below-or-equal candidate; if none brackets, use the latest
confirmed high and low). Computes the directional retracement table +
extensions, marks which retracement level the current close is nearest, and
reports the swing's ts/price. `{"swing": {...}, "retracements": {...},
"extensions": {...}, "nearest_retracement": {...}|None, "classification":
"hypothetical", "as_of_utc": str}`.

### C. `stocklens/relative.py` + `stocklens/regime.py` (Agent C)

```python
# relative.py
SECTOR_ETF_MAP: dict[str, str]   # GICS sector name -> sector ETF ticker
                                 # (Technology→XLK, Financials→XLF, Energy→XLE,
                                 #  Health Care→XLV, Industrials→XLI,
                                 #  Consumer Discretionary→XLY,
                                 #  Consumer Staples→XLP, Utilities→XLU,
                                 #  Materials→XLB, Real Estate→XLRE,
                                 #  Communication Services→XLC)
```

```python
def performance_table(frames: dict[str, pd.DataFrame], windows=(21, 63, 126)) -> dict
```
`frames` maps label→frame (e.g. `{"SCHD": df, "SPY": spy_df, "QQQ": qqq_df}`).
Aligns all frames on common timestamps (inner join of indexes). For each label
and each window w (trading bars): total return % over the last w aligned bars.
Returns `{"windows": {"21": {"SCHD": 1.2, "SPY": 0.8, ...}, ...},
"labels": [...], "aligned_bars": int, "classification": "measured",
"as_of_utc": str}`. Labels with < w aligned bars → null for that window.

```python
def relative_strength(symbol_frame, benchmark_frames: dict[str, pd.DataFrame],
                      windows=(21, 63, 126)) -> dict
```
RS ratio line = symbol cumulative return index / benchmark cumulative return
index over aligned bars (base 1.0 at window start). For each benchmark:
per-window RS ratio (final value), RS line vs its own SMA50 (above/below),
and whether the symbol outperformed over each window. Overall `outperformance`:
mean of per-window RS ratios across benchmarks (None if no benchmark data).
Returns `{"benchmarks": {"SPY": {"rs_21","rs_63","rs_126","vs_sma50",
"outperformed_126"}}, "overall": float|None, "classification": "measured",
"as_of_utc": str}`.

```python
# regime.py
def detect_regime(benchmark_frame, symbol_frame=None, lookback=252) -> dict
```
Deterministic rules on the BENCHMARK (default SPY); `symbol_frame` adds a
per-symbol trend read but never changes the market regime:
- `atr_pct = atr(14)/close` on the benchmark; its percentile within `lookback`.
- `realized_vol_20` = stdev of daily log returns × √252, percentile within
  `lookback`.
- Regime (first match wins, rules echoed in `rules_fired`):
  1. `high_vol` if atr_pct percentile ≥ 90 OR realized_vol percentile ≥ 90
  2. `bullish` if close > SMA200 AND SMA50 > SMA200 AND 21-bar return > +2%
  3. `bearish` if close < SMA200 AND SMA50 < SMA200 AND 21-bar return < −2%
  4. otherwise `sideways`
Returns `{"regime": str, "rules_fired": [str], "inputs": {"close","sma50",
"sma200","atr_pct","atr_pct_pctile","realized_vol_20","ret_21_pct", ...},
"symbol_trend": {"trend": "up"|"down"|"flat"}|None,
"classification": "interpreted", "as_of_utc": str}`. Insufficient history
(< 60 bars) → regime `"unknown"` + note.

```python
def divergence_scan(df, rsi_n=14, lookback=90, window=3) -> dict
```
Regular AND hidden divergences for RSI and MACD histogram, pivot-confirmed
only (a pivot at index i is used only when `i + window <= len(df) - 1`...
i.e. confirmed within the frame — no look-ahead):
- Regular bullish: price lower low, oscillator higher low.
- Regular bearish: price higher high, oscillator lower high.
- Hidden bullish: price HIGHER low, oscillator LOWER low (continuation).
- Hidden hidden→ bearish: price LOWER high, oscillator HIGHER high.
Reuse `analysis.detect_divergence` for the regular cases (pass RSI and MACD
histogram); implement hidden cases with the same pivot machinery locally.
Returns `{"rsi": [...], "macd_histogram": [...], "active_bullish": bool,
"active_bearish": bool, "most_recent": {...}|None,
"classification": "interpreted", "as_of_utc": str}` — each event dict carries
`type` (regular/hidden × bullish/bearish), `indicator`, `ts` pairs, prices.

### D. Core orchestrator `stocklens/ta.py` (parent agent — do not delegate)

Public API (frozen contract for endpoints/CLI/dashboard):

```python
def strength_levels(df, lookback=120, tolerance_pct=1.5, max_levels=6) -> list[dict]
```
Builds on `analysis.find_support_resistance` clusters; enriches each with:
`strength` 0–100 = 40·min(touches/5,1) + 25·recency + 25·volume_at_level +
10·roundness, where recency = max(0, 1 − bars_since_last_touch/lookback),
volume_at_level = volume within ±tolerance_pct of the level / mean volume per
bar (capped at 1), roundness = 1 if the level is within 0.1% of a "round"
price (multiple of 5 for price < 50, else 10/25/50 steps), else 0.
Plus `"distance_pct"` from the latest close. Returns the cluster dicts
enriched (keys: price, touches, kind, strength, components, distance_pct).

```python
def detect_breakouts(df, levels, lookback=60, rvol_min=1.2, confirm_bars=2) -> list[dict]
```
Scans the last `lookback` bars for closes crossing a level:
- `breakout` (resistance) / `breakdown` (support) when close crosses beyond
  the level and stays outside for `confirm_bars` bars;
- `false_breakout` when the close crosses beyond but closes back inside within
  `confirm_bars` bars.
Each event: `{"type", "level_price", "ts", "close", "rvol": float|None,
"volume_confirmed": bool (rvol ≥ rvol_min at the cross bar),
"classification": "interpreted"}`.

```python
def timeframe_snapshot(df, timeframe, symbol="") -> dict
```
Per-timeframe read: trend (`close` vs SMA20/SMA50 → "up"/"down"/"flat"),
RSI(14) last value + state, top-3 strength levels, session VWAP distance,
latest regime-relevant inputs. `{"timeframe", "trend", "rsi", "levels",
"vwap_distance_pct", "bars": int, "classification": "interpreted", ...}`.

```python
def multi_timeframe(symbol, timeframes=("15m","1h","1d","1wk"), period=None,
                    fetch=None) -> dict
```
Fetches each timeframe via the injected `fetch` callable (default
`data.fetch_history`; tests inject fixtures), builds snapshots, computes
`agreement`: fraction of TFs sharing the dominant trend direction, and
`aligned`: bool (≥ 2/3 agree). Per-TF errors collected in `"errors"` (never
abort the whole call). Note: intraday TFs are DELAYED data — the payload says
so per timeframe.

```python
def technical_score(df, levels=None, divergences=None, rvol=None,
                    relative=None, regime=None) -> dict
```
0–100 score, components (each 0–100 sub-score × weight; overall = Σ w·s / Σ w
over AVAILABLE components — missing components are skipped and their weight
redistributed, documented in `"weights_used"`):
| component | weight | rules (all deterministic, documented in code) |
|---|---|---|
| trend | 20 | 25 pts each: close>SMA20, close>SMA50, close>SMA200, SMA20>SMA50>SMA200 |
| momentum | 15 | RSI part (0–50): ≥70→35, 55–70→50, 45–55→40, 30–45→25, <30→15; MACD part (0–50): hist>0&rising→50, hist>0&falling→35, hist<0&rising→30, else→15 |
| volume | 15 | RVOL: ≥2→100, ≥1.5→80, ≥1.2→65, ≥0.8→50, else→35; ±10 if last-5-bar move confirmed by volume_confirmation (capped 0–100) |
| structure | 15 | breakout w/ volume→100; close <2% above nearest support→70; between levels→50; below nearest support→20 |
| relative | 15 | overall RS: ≥1.05→90, ≥1.0→65, ≥0.95→45, else→20 (skipped if no benchmark) |
| volatility | 10 | ATR% percentile ≤50→70, ≤90→50, else→25 |
| divergence | 10 | active bullish→85, active bearish→15, both or none→50 |
Returns `{"score": float (0–100, 1 decimal), "band": "bullish"|"bearish"|"neutral"
(≥65/≤35/else), "components": [{"name","score","weight","weight_used",
"evidence": [str], "inputs": {...}}], "weights_used": {...},
"classification": "interpreted", "as_of_utc": str,
"disclaimer": "technical reading, not a prediction"}`.

```python
def validate_signals(symbol_df_frames, score_fn=None, horizons=(5, 20),
                     step=5, max_evals=60) -> dict
```
Historical, look-ahead-free validation: for up to `max_evals` bars sampled
every `step` bars from the END of the frame backwards (so the earliest
evaluated bar still has ≥ 60 bars of history), calls the production scoring
path on `df.iloc[:t+1]` (causal by construction), records score+band, then the
forward return over each horizon (`close[t+h]/close[t] − 1`, null when t+h
exceeds the frame). Returns `{"evaluations": N, "by_band": {"bullish":
{"n","fwd_5d_mean_pct","fwd_20d_mean_pct","positive_5d_pct"}, ...},
"classification": "measured", "disclaimer": "historical validation of the
scoring rules on past data — NOT a prediction", "as_of_utc": str}`.

```python
def technical_package(symbol, timeframes=("15m","1h","1d","1wk"),
                      lookback=None, benchmarks=True, sector_etf=None,
                      fetch=None, fetch_info=None) -> dict
```
Assembles everything for the API/CLI/dashboard:
```python
{"symbol", "generated_at_utc", "source", "fetched_at_utc",
 "primary": {...snapshot+levels+breakouts+volume profile+rvol+vwap+fib+
            divergences+score+regime(symbol view)...},
 "timeframes": {...multi_timeframe...},
 "benchmarks": {"spy": {...}, "qqq": {...}, "sector": {...}|None},
 "relative_strength": {...}, "regime": {...},
 "scenarios": {...build_scenarios output + invalidation...},
 "validation": {...}|None (only when validate=True),
 "errors": [...], "classification_legend": {...}}
```
`fetch`/`fetch_info` are injectable for offline tests (default
`data.fetch_history` / yfinance info for sector lookup). Sector lookup
failure → sector benchmark skipped, noted in `errors` (degrade, don't fail).

### E. Extensions (parent agent)

- `scenarios.build_scenarios` output gains per-scenario `"invalidation"`:
  the level (from strength levels) whose break would negate the scenario, with
  `"classification": "interpreted"`. Existing keys unchanged (v0.2 contract).
- `alerts.py` new condition grammar (same `add_alert`/`check_alerts` flow,
  12 h cooldown, exit code 3 on fire):
  `score_above:SYM:N`, `score_below:SYM:N`, `rvol_above:SYM:N`,
  `breakout_above:SYM`, `breakdown_below:SYM`, `vwap_above:SYM`,
  `vwap_below:SYM`, `regime:SYM:bullish|bearish|sideways|high_vol`.
  Condition evaluation uses the v0.3 engine functions on fresh fetches;
  per-condition fetch errors are recorded, not fatal.
- `web/app.py`: `GET /api/ta/{symbol}` (query: `timeframes`, `validate`,
  `benchmarks`) — authenticated, provider-budgeted (NOT a cheap path), strict
  `_symbol()` validation. Response = `technical_package` payload.
- `cli.py`: `stocklens ta SYMBOL [--timeframes a,b,c] [--lookback N]
  [--no-benchmarks] [--validate] [--json]`.
- Dashboard: new `#/ta/{symbol}` view (delegated after backend freeze):
  score gauge + component breakdown, multi-TF agreement table, levels with
  strength bars, breakout timeline, volume profile (Plotly), VWAP/Fib panels,
  RS vs benchmarks, regime badge, divergences, scenarios + invalidation,
  validation stats. Every panel shows its classification label.
- Version → `0.3.0` after the suite is green; skill `SKILL.md` updated.

## Verification instruments

LUNR, SCHD, YMAX, VTI, SPY (SPY doubles as the default regime benchmark).
Live verification runs against Yahoo (delayed) — payloads must carry source
labels; no fabricated numbers anywhere.