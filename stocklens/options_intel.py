"""Options intelligence for stocklens — v0.4 (docs/v04-contract.md §3).

Pure computation over :func:`stocklens.options.fetch_chain` payloads with an
injectable fetch (``fetch=None`` default → ``options.fetch_chain``). Every
function is deterministic, never fabricates data (missing inputs become
``None`` plus an explicit ``note``), and every output block carries
``classification`` (``measured`` for provider data, ``calculated`` for model
outputs, ``historical`` for the local snapshot log) and ``data_class`` per
contract §0.2.

Public API (contract §3):

- :func:`unusual_activity`    — ratio-based UOA detection (volume/OI, volume vs
  chain median per type). Thresholds are parameters and echoed in the payload.
- :func:`max_pain`            — OI-weighted intrinsic pain per candidate strike.
- :func:`liquidity_score`     — 0–100 chain composite (weights below).
- :func:`iv_skew`             — mean valid IV per moneyness bucket + put/call slope.
- :func:`term_structure`      — ATM IV per expiry, contango/backwardation.
- :func:`probabilities`       — lognormal ITM probabilities + ±1σ/±2σ bands.
- :func:`expiration_calendar` — provider expiry list with cadence labels.
- :func:`iv_snapshot_log` / :func:`record_iv_snapshot` — local JSONL history.
- :func:`payoff` / :func:`standard_payoffs` / :func:`render_payoff_html` —
  analysis-only payoff engine (8 standard strategies) + self-contained HTML.
- :func:`options_package`     — the frozen §3.9 payload for API/CLI/dashboard.

Documented conventions where the contract leaves interpretation open:

Liquidity score weights (contract §3.3):
- ``quote_coverage`` (30): share of contracts with bid AND ask present and
  positive.
- ``spread_tightness`` (30): ``1 − median(spread/mid)``, clamped to [0, 1],
  over contracts with a valid positive mid only.
- ``volume_share`` (20): ``total_volume / (total_volume + total_OI)``;
  unavailable when no volume is reported or the sum is 0.
- ``oi_depth`` (20): log-scaled total OI,
  ``min(log1p(total_OI) / log1p(500_000), 1.0)`` (500k contracts → 1.0).
Unavailable components are excluded from the weighted mean with renormalized
weights + a note — never padded with zeros. Grades: ``excellent`` ≥ 80,
``good`` ≥ 65, ``fair`` ≥ 50, ``poor`` ≥ 30, else ``illiquid``.

IV skew buckets (contract §3.4): ``moneyness = strike / spot`` (contract
definition; note this is the inverse of the per-contract ``moneyness`` field
in options.py, which is spot/strike). Bucket edges at ±2.5%/±10% from spot:
``deep_otm_put`` m ≥ 1.10, ``otm_put`` 1.025 < m < 1.10, ``atm``
0.975 ≤ m ≤ 1.025, ``otm_call`` 0.90 < m < 0.975, ``deep_otm_call`` m ≤ 0.90.
``slope`` = mean OTM-put IV − mean OTM-call IV in vol points when both exist.

Term structure: the contract shows ``"contango|backwardation": bool|None``;
this module reports BOTH a single label field ``structure`` ∈
``contango|backwardation|flat|None`` AND boolean ``contango``/``backwardation``
fields, so consumers can pick either reading. ATM IV per expiry = mean of the
call+put IVs at the strike nearest spot (iv_valid contracts).

Payoff engine (contract §3.8):
- All values are PER-SHARE × qty — no 100× contract multiplier is applied, so
  ``covered_call`` pairs one option contract (qty 1) with one share unit
  (qty 1). Units are uniform and the math stays deterministic; breakevens are
  multiplier-independent.
- Grid: min/max leg strikes ±20%, 81 points inclusive (documented in contract).
  ``max_profit``/``max_loss`` are evaluated on that grid; BOUNDEDNESS is
  decided analytically from the net exposure as S→∞ (net long calls/stock →
  unbounded profit; net short → unbounded loss) so ``None`` + note replaces
  ``Infinity`` (JSON cannot serialize it).
- ``net_premium`` = net cash received per share (credits positive, debits
  negative). ``max_profit`` = best-case P&L on the grid (None when unbounded);
  ``max_loss`` = worst-case loss MAGNITUDE on the grid, >= 0 (None when
  unbounded) — a long call therefore reports ``max_loss == premium``.
  ``premium_missing`` flags legs (option or stock) without a premium: the
  payoff is then NOT computed (points empty, metrics None) — a missing
  premium is never treated as 0. ``standard_payoffs`` skips such strategies
  (``payoff: None`` + note).
- ``standard_payoffs`` builds the 8 standard strategies from the chain's ATM
  strike, the adjacent strike step, and mid premiums when available. Entries
  that cannot be built (missing strikes/premises) carry ``payoff: None`` +
  note; a chain-level fetch failure returns ``[]`` (the caller notes it).

Unusual activity (contract §3.1): a contract is evaluated when its volume is
reported and ≥ ``min_volume`` (noise floor). The per-type median volume is
computed over ALL contracts of that type with reported volume. Flags:
``high_vol_oi`` (volume/OI ≥ ``vol_oi_min``, OI > 0 required), ``new_position``
(OI 0/None with volume ≥ ``min_volume``), ``above_median_volume``
(volume/median ≥ ``vol_zscore_min``).

Rules carried from options.py: European-style BS approximations, delayed
provider quotes (up to 15 min), OI updated once daily (intraday OI is
stale-by-design), and this module NEVER places, routes or executes trades.
"""
from __future__ import annotations

import json
import math
import re
import statistics
from datetime import datetime, timezone
from pathlib import Path

from . import config
from . import options as _options

__all__ = [
    "unusual_activity",
    "max_pain",
    "liquidity_score",
    "iv_skew",
    "term_structure",
    "probabilities",
    "expiration_calendar",
    "iv_snapshot_log",
    "record_iv_snapshot",
    "payoff",
    "standard_payoffs",
    "render_payoff_html",
    "options_package",
    "STANDARD_STRATEGIES",
]

STANDARD_STRATEGIES = (
    "long_call",
    "long_put",
    "covered_call",
    "bull_call_spread",
    "bear_put_spread",
    "long_straddle",
    "long_strangle",
    "iron_condor",
)

CLASSIFICATION_LEGEND: dict[str, str] = {
    "measured": "computed directly from provider (Yahoo) data — delayed up to 15 min",
    "calculated": (
        "deterministic model output computed from the inputs named in the block"
    ),
    "historical": (
        "locally accumulated snapshot data — history accrues from first "
        "collection; never backfilled or synthesized"
    ),
    "live": "real-time data (not used by this module)",
    "delayed": "provider data delayed up to 15 min (Yahoo options quotes)",
}

_OI_DEPTH_CAP = 500_000.0  # contracts -> oi_depth 1.0 (log-scaled)
_LIQ_WEIGHTS = {
    "quote_coverage": 30,
    "spread_tightness": 30,
    "volume_share": 20,
    "oi_depth": 20,
}
_SKEW_BUCKETS = (
    "deep_otm_put",
    "otm_put",
    "atm",
    "otm_call",
    "deep_otm_call",
)
_OCC_DATE_RE = re.compile(r"(\d{6})[CP]")
_PAYOFF_GRID_POINTS = 81

_ASSUMPTIONS_SUBSET_KEYS = (
    "return_distribution",
    "implied_volatility",
    "iv_validity",
    "exercise_style",
    "risk_free_rate",
    "dividends",
    "time_to_expiry",
    "mid_price",
    "scope",
)


# --------------------------------------------------------------------------- #
# small local helpers (deterministic; no network)
# --------------------------------------------------------------------------- #
def _utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _num(v):
    """float or None (NaN/None/inf-safe). Never fabricates a number."""
    if v is None:
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    if math.isnan(f) or math.isinf(f):
        return None
    return f


def _parse_exp(s):
    """'YYYY-MM-DD' -> aware datetime at 00:00 UTC, else None."""
    if not s:
        return None
    try:
        return datetime.strptime(str(s), "%Y-%m-%d").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _norm_cdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def _default_fetch(symbol: str, expiry: str | None = None) -> dict:
    """Default fetch: :func:`stocklens.options.market_chain` (Schwab when
    connected, else Yahoo)."""
    return _options.market_chain(symbol, expiry)


def _expiry_from_symbol(contract_symbol: str):
    """Parse the OCC-style expiry (YYMMDD) from a contract symbol."""
    m = _OCC_DATE_RE.search(contract_symbol or "")
    if not m:
        return None
    digits = m.group(1)
    yy, mm, dd = int(digits[0:2]), int(digits[2:4]), int(digits[4:6])
    if not (1 <= mm <= 12 and 1 <= dd <= 31):
        return None
    return f"20{yy:02d}-{mm:02d}-{dd:02d}"


def _contracts(chain) -> list[dict]:
    if not isinstance(chain, dict):
        return []
    return [c for c in (chain.get("contracts") or []) if isinstance(c, dict)]


def _time_to_expiry(selected_expiry):
    """(T_years, dte) from an expiry date string, or (None, None)."""
    exp_dt = _parse_exp(selected_expiry)
    if exp_dt is None:
        return None, None
    delta = exp_dt - datetime.now(timezone.utc)
    return delta.total_seconds() / 86400.0 / 365.25, delta.days


def _atm_strike(contracts: list[dict], spot):
    """Strike closest to spot (quote_valid preferred), else None."""
    spot = _num(spot)
    if spot is None or spot <= 0:
        return None
    for prefer_valid in (True, False):
        strikes = [
            _num(c.get("strike"))
            for c in contracts
            if _num(c.get("strike"))
            and (c.get("quote_valid") or not prefer_valid)
        ]
        if strikes:
            return min(strikes, key=lambda k: abs(k - spot))
    return None


def _labels(classification: str, data_class: str, source: str) -> dict:
    return {
        "classification": classification,
        "data_class": data_class,
        "source": source,
    }


def _origin(chain) -> tuple[str, str]:
    """(data_class, source) of a chain: Yahoo's is delayed; Schwab's is
    ``live`` only when Schwab itself said so."""
    if isinstance(chain, dict) and chain.get("source") == "schwab":
        return "live" if chain.get("delay") == "realtime" else "delayed", "schwab"
    return "delayed", "yahoo"


def _for_source(texts: dict, chain) -> dict:
    """Legend and assumption texts naming the provider really used."""
    data_class, source = _origin(chain)
    if source != "schwab":
        return dict(texts)
    out = {k: v.replace("(Yahoo)", "(Schwab)") for k, v in texts.items()}
    if "measured" in out:
        out.update(measured="computed directly from provider (Schwab) data",
                   delayed="provider data that Schwab marks as delayed, or does not mark",
                   live="provider data that Schwab marks as real-time")
    return out


# --------------------------------------------------------------------------- #
# 3.1 unusual_activity
# --------------------------------------------------------------------------- #
def unusual_activity(
    chain,
    vol_oi_min: float = 3.0,
    vol_zscore_min: float = 2.0,
    min_volume: int = 100,
) -> dict:
    """Ratio-based unusual-activity detection over one expiry's contracts.

    See the module docstring for the flag rules. Provider volume/OI data →
    ``measured`` / ``delayed``. Empty chain or no volume data → empty events
    + note. Thresholds are echoed in the payload.
    """
    out = {
        "events": [],
        "count": 0,
        "thresholds": {
            "vol_oi_min": vol_oi_min,
            "vol_zscore_min": vol_zscore_min,
            "min_volume": min_volume,
        },
        "note": "",
        **_labels("measured", *_origin(chain)),
    }
    contracts = _contracts(chain)
    selected = chain.get("selected_expiry") if isinstance(chain, dict) else None

    # per-type median volume over contracts with reported volume
    volumes_by_type: dict[str, list[float]] = {"call": [], "put": []}
    for c in contracts:
        v = _num(c.get("volume"))
        if v is not None and c.get("type") in volumes_by_type:
            volumes_by_type[c["type"]].append(v)
    medians = {
        t: (statistics.median(vs) if vs else None)
        for t, vs in volumes_by_type.items()
    }

    if not contracts:
        out["note"] = "chain contains no contracts — no unusual-activity evaluation possible"
        return out
    if not any(vs for vs in volumes_by_type.values()):
        out["note"] = "no volume data reported — unusual-activity detection unavailable"
        return out

    notes = []
    for c in contracts:
        v = _num(c.get("volume"))
        if v is None or v < min_volume:
            continue  # noise floor: not enough reported volume to evaluate
        oi = _num(c.get("open_interest"))
        kind = c.get("type")
        median = medians.get(kind)
        flags: list[str] = []

        vol_oi_ratio = None
        if oi is not None and oi > 0:
            vol_oi_ratio = v / oi
            if vol_oi_ratio >= vol_oi_min:
                flags.append("high_vol_oi")
        elif (oi is None or oi == 0) and v >= min_volume:
            flags.append("new_position")

        vs_median = None
        if median and median > 0:
            vs_median = v / median
            if vs_median >= vol_zscore_min:
                flags.append("above_median_volume")

        if not flags:
            continue
        out["events"].append(
            {
                "contract_symbol": c.get("contract_symbol"),
                "type": kind,
                "strike": _num(c.get("strike")),
                "expiry": _expiry_from_symbol(str(c.get("contract_symbol") or ""))
                or selected,
                "volume": v,
                "open_interest": oi,
                "vol_oi_ratio": vol_oi_ratio,
                "vs_median": vs_median,
                "flags": flags,
                "ts_utc": _utcnow(),
            }
        )

    out["count"] = len(out["events"])
    if out["events"]:
        out["note"] = (
            f"{out['count']} unusual-activity event(s) on the selected expiry; "
            "ratio-based detection (no per-contract volume history exists)"
        )
    else:
        out["note"] = "no contracts met the unusual-activity thresholds"
    if medians.get("call") in (None, 0) or medians.get("put") in (None, 0):
        notes.append("a per-type median volume is 0 or unavailable — vs_median None for that type")
    if notes:
        out["note"] += "; " + "; ".join(notes)
    return out


# --------------------------------------------------------------------------- #
# 3.2 max_pain
# --------------------------------------------------------------------------- #
def max_pain(chain) -> dict:
    """Max-pain strike: minimizes Σ OI × intrinsic value at expiry.

    Pain at candidate expiry price S: calls contribute OI × max(S − K, 0),
    puts contribute OI × max(K − S, 0). Contracts without OI contribute
    nothing (never assumed 0 for missing data — noted). No OI anywhere →
    ``strike`` None + note. ``calculated``.
    """
    out = {
        "strike": None,
        "total_pain": None,
        "pain_curve": [],
        "note": "",
        **_labels("calculated", "calculated", "computed"),
    }
    contracts = _contracts(chain)
    if not contracts:
        out["note"] = "chain contains no contracts — max pain not computable"
        return out

    strikes = sorted({_num(c.get("strike")) for c in contracts if _num(c.get("strike"))})
    strikes = [s for s in strikes if s and s > 0]
    oi_contracts = [
        c for c in contracts if (_num(c.get("open_interest")) or 0) > 0 and _num(c.get("strike"))
    ]
    missing_oi = sum(
        1 for c in contracts if _num(c.get("open_interest")) is None
    )
    if not strikes:
        out["note"] = "no strike data — max pain not computable"
        return out
    if not oi_contracts:
        out["note"] = (
            "no open-interest data — max pain not computable (never fabricated); "
            "note OI updates once daily post-settlement"
        )
        return out

    curve = []
    for s in strikes:
        pain = 0.0
        for c in oi_contracts:
            k = _num(c["strike"])
            oi = _num(c["open_interest"])
            if c.get("type") == "call":
                pain += oi * max(s - k, 0.0)
            elif c.get("type") == "put":
                pain += oi * max(k - s, 0.0)
        curve.append({"strike": s, "pain": pain})

    best = min(curve, key=lambda p: p["pain"])
    out["strike"] = best["strike"]
    out["total_pain"] = best["pain"]
    out["pain_curve"] = curve
    out["note"] = (
        "Total pain = Σ over contracts of open interest × intrinsic value at "
        "expiry, evaluated at each candidate strike; the max-pain strike "
        "minimizes it. Intraday OI is stale-by-design (updated once daily "
        "post-settlement)."
    )
    if missing_oi:
        out["note"] += f" {missing_oi} contract(s) without reported OI were excluded."
    return out


# --------------------------------------------------------------------------- #
# 3.3 liquidity_score
# --------------------------------------------------------------------------- #
def _grade(score: float) -> str:
    if score >= 80:
        return "excellent"
    if score >= 65:
        return "good"
    if score >= 50:
        return "fair"
    if score >= 30:
        return "poor"
    return "illiquid"


def liquidity_score(chain) -> dict:
    """Chain-level 0–100 liquidity composite (weights in module docstring).

    Unavailable components are excluded from the weighted mean with
    renormalized weights + note. No components available → ``score`` None +
    note. ``calculated``.
    """
    out = {
        "score": None,
        "grade": None,
        "components": {},
        "note": "",
        **_labels("calculated", "calculated", "computed"),
    }
    contracts = _contracts(chain)
    if not contracts:
        out["note"] = "chain contains no contracts — liquidity score not computable"
        return out

    total = len(contracts)
    components: dict[str, dict] = {}

    # quote_coverage (30): bid AND ask present and positive
    quoted = sum(
        1
        for c in contracts
        if (_num(c.get("bid")) or 0) > 0 and (_num(c.get("ask")) or 0) > 0
    )
    components["quote_coverage"] = {"value": quoted / total, "available": True}

    # spread_tightness (30): 1 - median(spread/mid), clamped, valid mids only
    spread_pcts = [
        _num(c.get("liquidity", {}).get("spread_pct_of_mid"))
        for c in contracts
        if _num(c.get("mid")) and _num(c.get("mid")) > 0
    ]
    spread_pcts = [p for p in spread_pcts if p is not None]
    if spread_pcts:
        tightness = 1.0 - statistics.median(spread_pcts)
        components["spread_tightness"] = {
            "value": max(0.0, min(1.0, tightness)),
            "available": True,
        }
    else:
        components["spread_tightness"] = {"value": None, "available": False}

    # volume_share (20): total volume / (total volume + total OI)
    vols = [_num(c.get("volume")) for c in contracts]
    ois = [_num(c.get("open_interest")) for c in contracts]
    vol_vals = [v for v in vols if v is not None]
    oi_vals = [o for o in ois if o is not None]
    tv, to = sum(vol_vals), sum(oi_vals)
    if vol_vals and (tv + to) > 0:
        components["volume_share"] = {"value": tv / (tv + to), "available": True}
    else:
        components["volume_share"] = {"value": None, "available": False}

    # oi_depth (20): log-scaled total OI, capped at 500k contracts -> 1.0
    if oi_vals:
        components["oi_depth"] = {
            "value": min(math.log1p(to) / math.log1p(_OI_DEPTH_CAP), 1.0),
            "available": True,
        }
    else:
        components["oi_depth"] = {"value": None, "available": False}

    for name, comp in components.items():
        comp["weight"] = _LIQ_WEIGHTS[name]

    available = {n: c for n, c in components.items() if c["available"]}
    if not available:
        out["components"] = components
        out["note"] = (
            "no liquidity component could be computed (no quotes, mids, "
            "volume or OI) — score not fabricated"
        )
        return out

    wsum = sum(_LIQ_WEIGHTS[n] for n in available)
    score = sum(_LIQ_WEIGHTS[n] * c["value"] for n, c in available.items()) / wsum * 100.0
    out["score"] = round(score, 1)
    out["grade"] = _grade(score)
    out["components"] = components
    out["note"] = (
        "Weighted composite: quote_coverage 30, spread_tightness 30, "
        "volume_share 20, oi_depth 20 (oi_depth log-scaled, 500k contracts → 1.0)."
    )
    excluded = sorted(set(_LIQ_WEIGHTS) - set(available))
    if excluded:
        out["note"] += (
            f" Excluded (unavailable, weights renormalized): {', '.join(excluded)}."
        )
    return out


# --------------------------------------------------------------------------- #
# 3.4 iv_skew + term_structure
# --------------------------------------------------------------------------- #
def _skew_bucket(moneyness: float) -> str:
    if moneyness >= 1.10:
        return "deep_otm_put"
    if moneyness > 1.025:
        return "otm_put"
    if moneyness >= 0.975:
        return "atm"
    if moneyness > 0.90:
        return "otm_call"
    return "deep_otm_call"


def iv_skew(chain) -> dict:
    """Mean valid IV per moneyness bucket + put/call slope (contract §3.4).

    ``moneyness = strike / spot`` (contract definition). Bucket edges at
    ±2.5%/±10% (documented in module docstring). ``slope`` = mean OTM-put IV −
    mean OTM-call IV when both exist, else None. Missing buckets → None +
    note. ``calculated`` from provider IV.
    """
    out = {
        "spot": None,
        "buckets": {b: {"mean_iv": None, "n": 0} for b in _SKEW_BUCKETS},
        "slope": None,
        "note": "",
        **_labels("calculated", "calculated", "computed"),
    }
    contracts = _contracts(chain)
    spot = _num(chain.get("spot")) if isinstance(chain, dict) else None
    out["spot"] = spot
    if spot is None or spot <= 0:
        out["note"] = "spot unavailable — IV skew not computable (never fabricated)"
        return out
    if not contracts:
        out["note"] = "chain contains no contracts — IV skew not computable"
        return out

    ivs_by_bucket: dict[str, list[float]] = {b: [] for b in _SKEW_BUCKETS}
    for c in contracts:
        if not c.get("iv_valid"):
            continue
        iv = _num(c.get("implied_volatility"))
        k = _num(c.get("strike"))
        if iv is None or not k or k <= 0:
            continue
        ivs_by_bucket[_skew_bucket(k / spot)].append(iv)

    missing = []
    for b in _SKEW_BUCKETS:
        vs = ivs_by_bucket[b]
        if vs:
            out["buckets"][b] = {"mean_iv": sum(vs) / len(vs), "n": len(vs)}
        else:
            missing.append(b)

    put_iv = out["buckets"]["otm_put"]["mean_iv"]
    call_iv = out["buckets"]["otm_call"]["mean_iv"]
    if put_iv is not None and call_iv is not None:
        out["slope"] = put_iv - call_iv
    if missing:
        out["note"] = (
            "buckets without valid IV are None: " + ", ".join(missing)
            + ". slope requires both the OTM-put and OTM-call buckets."
        )
    else:
        out["note"] = (
            "Buckets: moneyness = strike/spot; edges at ±2.5%/±10% from spot. "
            "slope = OTM put IV − OTM call IV (vol points)."
        )
    return out


def _atm_iv_for_chain(chain) -> tuple[float | None, float | None]:
    """(atm_strike, atm_iv) — mean call+put IV at the strike nearest spot."""
    contracts = _contracts(chain)
    spot = _num(chain.get("spot")) if isinstance(chain, dict) else None
    if spot is None or spot <= 0 or not contracts:
        return None, None
    valid = [
        c
        for c in contracts
        if c.get("iv_valid")
        and _num(c.get("implied_volatility"))
        and _num(c.get("strike"))
    ]
    if not valid:
        return None, None
    nearest = min(valid, key=lambda c: abs(_num(c["strike"]) - spot))
    strike = _num(nearest["strike"])
    same = [c for c in valid if _num(c.get("strike")) == strike]
    ivs = [_num(c.get("implied_volatility")) for c in same]
    return strike, sum(ivs) / len(ivs)


def term_structure(chains_by_expiry: dict) -> dict:
    """ATM IV per expiry from {expiry: chain} payloads (contract §3.4).

    Needs ≥2 expiries with computable ATM IV → else note + structure None.
    ``contango``: ATM IV rises with DTE; ``backwardation``: falls. See module
    docstring for the field-shape interpretation. ``calculated``.
    """
    out = {
        "points": [],
        "structure": None,
        "contango": None,
        "backwardation": None,
        "note": "",
        **_labels("calculated", "calculated", "computed"),
    }
    if not isinstance(chains_by_expiry, dict) or not chains_by_expiry:
        out["note"] = "no expiry chains provided — term structure not computable"
        return out

    notes = []
    for expiry in sorted(chains_by_expiry):
        chain = chains_by_expiry[expiry]
        dte = _time_to_expiry(expiry)[1]
        strike, atm_iv = _atm_iv_for_chain(chain)
        if atm_iv is None:
            notes.append(f"{expiry}: ATM IV unavailable (no valid IV near spot)")
        out["points"].append({"expiry": expiry, "dte": dte, "atm_iv": atm_iv})

    pts = [p for p in out["points"] if p["atm_iv"] is not None]
    if len(out["points"]) < 2:
        out["note"] = (
            "term structure needs ≥2 expiries — only "
            f"{len(out['points'])} provided"
        )
        if notes:
            out["note"] += "; " + "; ".join(notes)
        return out
    if len(pts) < 2:
        out["note"] = (
            "fewer than 2 expiries have a computable ATM IV — structure not "
            "determined" + ("; " + "; ".join(notes) if notes else "")
        )
        return out

    first, last = pts[0], pts[-1]
    if last["atm_iv"] > first["atm_iv"]:
        structure, contango, backwardation = "contango", True, False
    elif last["atm_iv"] < first["atm_iv"]:
        structure, contango, backwardation = "backwardation", False, True
    else:
        structure, contango, backwardation = "flat", False, False
    out["structure"] = structure
    out["contango"] = contango
    out["backwardation"] = backwardation
    out["note"] = (
        "ATM IV per expiry = mean call+put IV at the strike nearest spot. "
        f"Structure compares the shortest ({first['expiry']}) and longest "
        f"({last['expiry']}) points."
        + ("; " + "; ".join(notes) if notes else "")
    )
    return out


# --------------------------------------------------------------------------- #
# 3.5 probabilities
# --------------------------------------------------------------------------- #
def probabilities(chain) -> dict:
    """Lognormal ITM probabilities + ±1σ/±2σ summary bands (contract §3.5).

    Same math as :func:`stocklens.options.black_scholes` ``prob_itm``:
    call N(d2), put N(−d2), d2 = (ln(S/K) + (r − σ²/2)T) / (σ√T), with the
    chain's risk-free rate (0.0 when unavailable) and each contract's own
    valid IV. σ band width = spot · IV_atm · √T. No valid IV → None values +
    note. ``calculated``.
    """
    out = {
        "per_strike": [],
        "atm_strike": None,
        "atm_iv": None,
        "T_years": None,
        "dte": None,
        "sigma_1": {"low": None, "high": None},
        "sigma_2": {"low": None, "high": None},
        "assumptions": "",
        "note": "",
        **_labels("calculated", "calculated", "computed"),
    }
    contracts = _contracts(chain)
    spot = _num(chain.get("spot")) if isinstance(chain, dict) else None
    r = _num(chain.get("risk_free_rate")) if isinstance(chain, dict) else None
    if r is None:
        r = 0.0
    selected = chain.get("selected_expiry") if isinstance(chain, dict) else None
    T, dte = _time_to_expiry(selected)
    out["T_years"], out["dte"] = T, dte

    if spot is None or spot <= 0:
        out["note"] = "spot unavailable — probabilities not computable (never fabricated)"
        return out
    if T is None or T <= 0:
        out["note"] = "selected expiry missing or expired (T <= 0) — probabilities not computable"
        return out

    valid = [
        c
        for c in contracts
        if c.get("iv_valid") and _num(c.get("implied_volatility")) and _num(c.get("strike"))
    ]
    if not valid:
        out["note"] = (
            "no contracts with valid IV — probabilities not computable; "
            "missing IV is never guessed"
        )
        return out

    for c in valid:
        k = _num(c["strike"])
        sigma = _num(c["implied_volatility"])
        d2 = (math.log(spot / k) + (r - 0.5 * sigma * sigma) * T) / (sigma * math.sqrt(T))
        prob = _norm_cdf(d2) if c.get("type") == "call" else _norm_cdf(-d2)
        out["per_strike"].append({"strike": k, "type": c.get("type"), "prob_itm": prob})

    # ATM IV for the sigma bands (mean call+put IV at the strike nearest spot)
    atm_strike, atm_iv = _atm_iv_for_chain(chain)
    out["atm_strike"], out["atm_iv"] = atm_strike, atm_iv
    if atm_iv is not None:
        sigma_dollars = spot * atm_iv * math.sqrt(T)
        out["sigma_1"] = {"low": spot - sigma_dollars, "high": spot + sigma_dollars}
        out["sigma_2"] = {"low": spot - 2.0 * sigma_dollars, "high": spot + 2.0 * sigma_dollars}
    else:
        out["note"] = "ATM IV unavailable — sigma bands are None"

    out["assumptions"] = (
        "Lognormal underlying returns; constant IV equal to the provider ATM "
        "IV (mean of call+put IV at the strike nearest spot); no jumps and no "
        "dividends modeled; T is time to the selected expiry "
        f"({selected}), computed as calendar days / 365.25; risk-free rate "
        f"r = {r} from the chain payload."
    )
    if not out["note"]:
        out["note"] = (
            "Per-strike prob_itm uses each contract's own valid IV; bands use "
            "the ATM IV. Model estimates, not forecasts."
        )
    return out


# --------------------------------------------------------------------------- #
# 3.6 expiration_calendar
# --------------------------------------------------------------------------- #
def _third_friday_day(year: int, month: int) -> int:
    """Day-of-month of the third Friday (first Friday <= 7th, so +14 <= 21)."""
    first_wday = datetime(year, month, 1).weekday()  # Mon=0 .. Fri=4
    days_to_friday = (4 - first_wday) % 7
    return 1 + days_to_friday + 14


def _cadence(expiry: str) -> str | None:
    """Third Friday of a month -> monthly (quarterly Mar/Jun/Sep/Dec, leap if
    Jan of a leap year); any other date -> weekly. Unparseable -> None."""
    dt = _parse_exp(expiry)
    if dt is None:
        return None
    if dt.day != _third_friday_day(dt.year, dt.month):
        return "weekly"
    if dt.month in (3, 6, 9, 12):
        return "quarterly"
    if dt.month == 1:
        y = dt.year
        is_leap = y % 4 == 0 and (y % 100 != 0 or y % 400 == 0)
        if is_leap:
            return "leap"
    return "monthly"


def _calendar_from_expirations(expirations: list, chain=None) -> dict:
    entries = []
    for e in expirations:
        e = str(e)
        entries.append({"expiry": e, "dte": _time_to_expiry(e)[1], "cadence": _cadence(e)})
    return {
        "expirations": entries,
        "nearest": entries[0]["expiry"] if entries else None,
        "note": (
            "Provider expiration list (delayed); cadence = third Friday of the "
            "month (quarterly Mar/Jun/Sep/Dec, leap if Jan of a leap year), "
            "otherwise weekly. Far-dated/LEAPS completeness is not guaranteed."
        ),
        **_labels("measured", *_origin(chain)),
    }


def expiration_calendar(symbol: str, fetch=None) -> dict:
    """Expiration calendar from the provider expiry list (contract §3.6).

    Fetches through *fetch* (default :func:`stocklens.options.fetch_chain`) —
    only the expiry list is used. Fetch failure → empty list + note, never
    fatal. ``delayed`` (provider list).
    """
    symbol = str(symbol).strip().upper()
    if not symbol:
        raise ValueError("symbol must be a non-empty string")
    fetch = fetch or _default_fetch
    try:
        chain = fetch(symbol)
    except Exception as exc:  # noqa: BLE001 — degrade, never fatal
        return {
            "expirations": [],
            "nearest": None,
            "note": f"expiration list unavailable: {exc} — no data fabricated",
            **_labels("measured", "delayed", "yahoo"),
        }
    expirations = chain.get("expirations") if isinstance(chain, dict) else None
    if not expirations:
        return {
            "expirations": [],
            "nearest": None,
            "note": "provider returned no expirations — calendar unavailable",
            **_labels("measured", "delayed", "yahoo"),
        }
    return _calendar_from_expirations(list(expirations), chain)


# --------------------------------------------------------------------------- #
# 3.7 iv_snapshot_log + record_iv_snapshot
# --------------------------------------------------------------------------- #
def _snapshot_path(symbol: str, path=None) -> Path:
    if path is not None:
        return Path(path)
    return config.DATA_DIR / "iv_snapshots" / f"{str(symbol).strip().upper()}.jsonl"


def record_iv_snapshot(chain, path=None, notes: list | None = None) -> None:
    """Append one JSONL snapshot for a successful chain fetch (contract §3.7).

    Record fields (contract §1): ``{ts_utc, expiry, atm_strike, atm_iv_call,
    atm_iv_put}``. Idempotent per symbol+expiry+UTC-date — re-running the same
    day replaces the earlier record (latest wins). ATM values that cannot be
    computed are stored as None (never fabricated). Write failures degrade to
    a note (appended to *notes* when given), never fatal.
    """
    try:
        if not isinstance(chain, dict):
            return
        contracts = _contracts(chain)
        expiry = chain.get("selected_expiry")
        if not contracts or not expiry:
            return  # not a successful fetch with data — nothing to record

        spot = _num(chain.get("spot"))
        atm_strike = None
        if spot is not None and spot > 0:
            valid = [
                c
                for c in contracts
                if c.get("iv_valid")
                and _num(c.get("implied_volatility"))
                and _num(c.get("strike"))
            ]
            if valid:
                nearest = min(valid, key=lambda c: abs(_num(c["strike"]) - spot))
                atm_strike = _num(nearest["strike"])

        record = {
            "ts_utc": _utcnow(),
            "source": _origin(chain)[1],
            "expiry": str(expiry),
            "atm_strike": atm_strike,
            "atm_iv_call": None,
            "atm_iv_put": None,
        }
        # per-side ATM IVs for the record fields
        if atm_strike is not None:
            record["atm_iv_call"] = next(
                (
                    _num(c.get("implied_volatility"))
                    for c in contracts
                    if c.get("type") == "call"
                    and c.get("iv_valid")
                    and _num(c.get("strike")) == atm_strike
                ),
                None,
            )
            record["atm_iv_put"] = next(
                (
                    _num(c.get("implied_volatility"))
                    for c in contracts
                    if c.get("type") == "put"
                    and c.get("iv_valid")
                    and _num(c.get("strike")) == atm_strike
                ),
                None,
            )

        p = _snapshot_path(chain.get("symbol") or "", path)
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        lines: list[str] = []
        if p.exists():
            for line in p.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    existing = json.loads(line)
                except json.JSONDecodeError:
                    lines.append(line)  # preserve unparseable lines verbatim
                    continue
                if isinstance(existing, dict) and existing.get("expiry") == record["expiry"] \
                        and (existing.get("source") or "yahoo") == record["source"]:
                    try:
                        existing_date = str(existing.get("ts_utc", ""))[:10]
                    except Exception:  # noqa: BLE001
                        existing_date = ""
                    if existing_date == today:
                        continue  # idempotent: one snapshot per expiry per UTC day
                lines.append(line)
        lines.append(json.dumps(record, sort_keys=False))
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("\n".join(lines) + "\n", encoding="utf-8")
    except Exception as exc:  # noqa: BLE001 — snapshot writes are best-effort
        if notes is not None:
            notes.append(f"iv snapshot not recorded: {exc}")


def iv_snapshot_log(symbol: str, path=None, source: str | None = None) -> dict:
    """Read the local IV snapshot log (contract §3.7, §1).

    ``source`` keeps only that provider's snapshots (older records without a
    source are Yahoo's) and the note says how many were left out, so one
    history never mixes providers.

    ``data/iv_snapshots/{SYMBOL}.jsonl`` — history accrues from first
    collection; never backfilled or synthesized. Empty/missing log → explicit
    note. Unparseable lines are skipped with a note. ``historical`` /
    ``local-snapshots``.
    """
    out = {
        "snapshots": [],
        "count": 0,
        "note": "",
        **_labels("historical", "historical", "local-snapshots"),
    }
    p = _snapshot_path(symbol, path)
    empty_note = (
        "no snapshots collected yet (log starts empty; history accrues from "
        "first collection)"
    )
    if not p.exists():
        out["note"] = empty_note
        return out
    try:
        raw = p.read_text(encoding="utf-8")
    except OSError as exc:
        out["note"] = f"snapshot log unreadable: {exc}"
        return out

    skipped = other = 0
    for line in raw.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            skipped += 1
            continue
        if isinstance(rec, dict):
            rec.setdefault("source", "yahoo")
            if source and rec["source"] != source:
                other += 1
                continue
            out["snapshots"].append(rec)
    out["count"] = len(out["snapshots"])
    out["note"] = (
        "Local snapshot log — one record per symbol+expiry+UTC day (latest "
        "wins); history accrues from first collection, never synthesized."
    )
    if skipped:
        out["note"] += f" {skipped} unparseable line(s) skipped."
    if out["count"] == 0:
        out["note"] = empty_note
    if source:
        out["other_source"] = other
    if other:
        out["note"] += f" {other} snapshot(s) from another source are not shown."
    return out


# --------------------------------------------------------------------------- #
# 3.8 payoff + standard_payoffs + render_payoff_html
# --------------------------------------------------------------------------- #
def _validate_leg(leg, idx: int) -> dict:
    if not isinstance(leg, dict):
        raise ValueError(f"leg {idx}: must be a dict")
    side = str(leg.get("side", "")).lower()
    kind = str(leg.get("type", "")).lower()
    if side not in ("long", "short"):
        raise ValueError(f"leg {idx}: side must be 'long' or 'short', got {leg.get('side')!r}")
    if kind not in ("call", "put", "stock"):
        raise ValueError(f"leg {idx}: type must be 'call', 'put' or 'stock', got {leg.get('type')!r}")
    qty = leg.get("qty")
    if not isinstance(qty, (int, float)) or isinstance(qty, bool) or qty == 0 or float(qty) != int(qty):
        raise ValueError(f"leg {idx}: qty must be a non-zero integer, got {qty!r}")
    strike = _num(leg.get("strike"))
    if kind in ("call", "put"):
        if strike is None or strike <= 0:
            raise ValueError(f"leg {idx}: {kind} legs require a positive strike")
    elif strike is not None:
        raise ValueError(f"leg {idx}: stock legs must not carry a strike")
    premium = _num(leg.get("premium"))
    if leg.get("premium") is not None and (premium is None or premium < 0):
        raise ValueError(f"leg {idx}: premium must be None or a non-negative number")
    return {"side": side, "type": kind, "strike": strike, "qty": int(qty), "premium": premium}


def _leg_pnl(leg: dict, S: float) -> float:
    sign = 1.0 if leg["side"] == "long" else -1.0
    prem = leg["premium"]  # payoff() guarantees non-None
    if leg["type"] == "stock":
        return sign * (S - prem) * leg["qty"]
    k = leg["strike"]
    intrinsic = max(S - k, 0.0) if leg["type"] == "call" else max(k - S, 0.0)
    return sign * (intrinsic - prem) * leg["qty"]


def payoff(legs, spot, contracts=None) -> dict:
    """Payoff of a legs list on a documented strike grid (contract §3.8).

    Per-share × qty units (no 100× multiplier — see module docstring). Grid:
    min/max leg strikes ±20%, 81 points inclusive. Boundedness of max_profit/
    max_loss is decided analytically (net exposure as S→∞): unbounded → None +
    note, never Infinity. Any leg with a missing premium → payoff not
    computed (points [], metrics None) + ``premium_missing`` flag; a missing
    premium is never treated as 0. ``calculated``. *contracts* is accepted for API
    symmetry and currently unused.
    """
    out = {
        "points": [],
        "max_profit": None,
        "max_loss": None,
        "breakevens": [],
        "net_premium": None,
        "premium_missing": False,
        "note": "",
        "spot": _num(spot),
        "legs": [],
        **_labels("calculated", "calculated", "computed"),
    }
    if not isinstance(legs, (list, tuple)) or not legs:
        out["note"] = "no legs provided — payoff not computable"
        return out
    try:
        norm = [_validate_leg(l, i) for i, l in enumerate(legs)]
    except ValueError as exc:
        out["note"] = f"invalid legs: {exc}"
        return out
    out["legs"] = norm

    missing = [f"leg {i} ({l['side']} {l['type']}"
               + (f" {l['strike']:g}" if l["strike"] is not None else "") + ")"
               for i, l in enumerate(norm) if l["premium"] is None]
    if missing:
        out["premium_missing"] = True
        out["note"] = ("premium_missing: no premium for " + ", ".join(missing)
                       + " — payoff not computed (a missing premium is never "
                       "treated as 0)")
        return out

    strikes = [l["strike"] for l in norm if l["strike"] is not None]
    s = _num(spot)
    if strikes:
        lo, hi = min(strikes) * 0.8, max(strikes) * 1.2
    elif s is not None and s > 0:
        lo, hi = s * 0.8, s * 1.2
    else:
        out["note"] = "no strikes and no spot — payoff grid undefined; nothing fabricated"
        return out
    if hi <= lo:
        out["note"] = "degenerate payoff grid — payoff not computable"
        return out

    n = _PAYOFF_GRID_POINTS
    step = (hi - lo) / (n - 1)
    points = []
    for i in range(n):
        S = lo + i * step
        pnl = sum(_leg_pnl(l, S) for l in norm)
        points.append({"spot": S, "pnl": pnl})
    out["points"] = points

    # net premium: credits positive, debits negative (per share × qty)
    out["net_premium"] = round(
        sum((-1.0 if l["side"] == "long" else 1.0) * l["premium"] * l["qty"] for l in norm),
        6,
    )

    # breakevens: sign changes between consecutive grid points (linear
    # interpolation). Flat zero runs (e.g. intrinsic-only payoff when a
    # premium is missing) collapse to the run boundary where P&L turns
    # positive/negative instead of listing every flat grid point; isolated
    # zero touches between opposite-sign neighbours count as crossings.
    breakevens = []
    n = len(points)
    i = 0
    while i < n:
        if points[i]["pnl"] == 0.0:
            j = i
            while j + 1 < n and points[j + 1]["pnl"] == 0.0:
                j += 1
            left = points[i - 1]["pnl"] if i > 0 else None
            right = points[j + 1]["pnl"] if j + 1 < n else None
            if i == j:  # isolated zero
                if (left is not None and (left < 0 or left * (right or 1.0) < 0)) or (
                    right is not None and right > 0
                ):
                    breakevens.append(points[i]["spot"])
            else:  # flat run: report the edges where P&L changes side
                if left is not None and left != 0.0:
                    breakevens.append(points[i]["spot"])
                if right is not None and right != 0.0:
                    breakevens.append(points[j]["spot"])
            i = j + 1
            continue
        if i + 1 < n and points[i]["pnl"] * points[i + 1]["pnl"] < 0:
            pa, pb = points[i]["pnl"], points[i + 1]["pnl"]
            t = pa / (pa - pb)
            breakevens.append(points[i]["spot"] + t * (points[i + 1]["spot"] - points[i]["spot"]))
        i += 1
    out["breakevens"] = sorted({round(x, 4) for x in breakevens})

    # boundedness from net exposure as S -> inf (puts are worthless there)
    slope_up = sum(
        (1.0 if l["side"] == "long" else -1.0) * l["qty"]
        for l in norm
        if l["type"] in ("call", "stock")
    )
    pnls = [p["pnl"] for p in points]
    notes = []
    if slope_up > 0:
        out["max_profit"] = None
        notes.append("profit unbounded (net long calls/stock) — max_profit None, never Infinity")
    else:
        out["max_profit"] = round(max(pnls), 6)
    if slope_up < 0:
        out["max_loss"] = None
        notes.append("loss unbounded (net short calls/stock) — max_loss None, never Infinity")
    else:
        # loss MAGNITUDE on the grid (>= 0): long call -> max_loss == premium
        out["max_loss"] = round(max(0.0, -min(pnls)), 6)
    out["note"] = (
        "Payoff per share × qty on a grid of min/max leg strikes ±20% "
        f"({_PAYOFF_GRID_POINTS} points); net_premium is net cash received "
        "(credits positive). " + (" ".join(notes))
    ).strip()
    return out


def _mid_at(contracts: list[dict], kind: str, strike) -> float | None:
    """Mid premium of a contract at (kind, strike), preferring quote_valid."""
    if strike is None:
        return None
    cands = [
        c
        for c in contracts
        if c.get("type") == kind
        and _num(c.get("strike")) == strike
        and _num(c.get("mid")) is not None
    ]
    if not cands:
        return None
    valid = [c for c in cands if c.get("quote_valid")] or cands
    return _num(valid[0].get("mid"))


def _payoffs_from_chain(chain, notes: list | None = None) -> list[dict]:
    """Build the 8 standard payoff entries from a chain payload."""
    contracts = _contracts(chain)
    spot = _num(chain.get("spot")) if isinstance(chain, dict) else None
    if not contracts or spot is None or spot <= 0:
        if notes is not None:
            notes.append(
                "standard payoffs unavailable — chain has no contracts or no spot"
            )
        return []

    strikes = sorted({_num(c.get("strike")) for c in contracts if _num(c.get("strike"))})
    atm = _atm_strike(contracts, spot)
    if atm is None or len(strikes) < 2:
        if notes is not None:
            notes.append("standard payoffs unavailable — cannot determine ATM strike/strike step")
        return []
    step = min(b - a for a, b in zip(strikes, strikes[1:]) if b > a)

    def K(offset_steps: float):
        """Strike offset_steps away from ATM, if listed; else None."""
        target = atm + offset_steps * step
        near = min(strikes, key=lambda k: abs(k - target))
        return near if abs(near - target) < step * 0.5 else None

    k_up1, k_dn1 = K(1), K(-1)
    k_up2, k_dn2 = K(2), K(-2)

    def prem(kind: str, strike):
        return _mid_at(contracts, kind, strike)

    specs = {
        "long_call": [("long", "call", atm, 1)],
        "long_put": [("long", "put", atm, 1)],
        "covered_call": [("long", "stock", None, 1), ("short", "call", atm, 1)],
        "bull_call_spread": [("long", "call", atm, 1), ("short", "call", k_up1, 1)],
        "bear_put_spread": [("long", "put", atm, 1), ("short", "put", k_dn1, 1)],
        "long_straddle": [("long", "call", atm, 1), ("long", "put", atm, 1)],
        "long_strangle": [("long", "call", k_up1, 1), ("long", "put", k_dn1, 1)],
        "iron_condor": [
            ("long", "put", k_dn2, 1),
            ("short", "put", k_dn1, 1),
            ("short", "call", k_up1, 1),
            ("long", "call", k_up2, 1),
        ],
    }

    entries = []
    for name in STANDARD_STRATEGIES:
        spec = specs[name]
        legs, missing = [], []
        ok = True
        for side, kind, strike, qty in spec:
            if kind == "stock":
                legs.append({"side": side, "type": kind, "strike": None, "qty": qty, "premium": spot})
                continue
            if strike is None:
                ok = False
                missing.append(f"{kind} strike not listed")
                break
            p = prem(kind, strike)
            if p is None:
                missing.append(f"{kind}@{strike} mid unavailable")
            legs.append({"side": side, "type": kind, "strike": strike, "qty": qty, "premium": p})
        if not ok:
            entries.append(
                {"strategy": name, "payoff": None, "note": "cannot build: " + "; ".join(missing)}
            )
            continue
        if missing:
            entries.append(
                {"strategy": name, "payoff": None,
                 "note": "payoff not computed — premium unavailable: " + "; ".join(missing)}
            )
            continue
        entry_note = ""
        try:
            p = payoff(legs, spot)
        except Exception as exc:  # noqa: BLE001 — per-strategy isolation
            p = None
            entry_note = f"payoff computation failed: {exc}"
        entries.append({"strategy": name, "payoff": p, "note": entry_note})
    return entries


def standard_payoffs(symbol: str, fetch=None, expiry: str | None = None) -> list[dict]:
    """The 8 standard strategy payoffs built from a live chain (contract §3.8).

    Returns a list of ``{"strategy", "payoff", "note"}`` entries. Strategies
    that cannot be built carry ``payoff: None`` + note; a chain-level fetch
    failure or contract-less chain returns ``[]`` (callers add the note).
    ``fetch=None`` → :func:`stocklens.options.fetch_chain`. ``expiry`` selects
    the chain expiry (integration extension for the §4.2 payoff route/CLI;
    the frozen ``standard_payoffs(symbol)`` call form keeps working).
    """
    symbol = str(symbol).strip().upper()
    if not symbol:
        raise ValueError("symbol must be a non-empty string")
    fetch = fetch or _default_fetch
    try:
        if expiry:
            try:
                chain = fetch(symbol, expiry=expiry)
            except TypeError:
                # Injected fetches may accept symbol only (frozen signature).
                chain = fetch(symbol)
        else:
            chain = fetch(symbol)
    except Exception:  # noqa: BLE001 — degrade to empty list
        return []
    data_class, source = _origin(chain)
    entries = _payoffs_from_chain(chain)
    for e in entries:                       # the payoff names the chain it was built from
        e.update(source=source, data_class=data_class, chain_as_of_utc=chain.get("fetched_at_utc"))
        if chain.get("fallback"):
            e["fallback"] = chain["fallback"]
    return entries


def _chain_text(origin: dict | None) -> str:
    """"yahoo (delayed) chain data of <time>" for the saved payoff page."""
    if not origin or origin.get("source") not in ("yahoo", "schwab"):
        return "provider (delayed) chain data"
    label = {"live": "real-time"}.get(origin.get("data_class"), "delayed")
    at = re.sub(r"[^0-9T:.+Z-]", "", str(origin.get("chain_as_of_utc") or "unknown time"))
    return f"{origin['source']} ({label}) chain data of {at or 'unknown time'}"


def render_payoff_html(payoff_dict, symbol: str, path=None, origin: dict | None = None) -> str | None:
    """Write a self-contained inline-JS payoff chart under charts/ (contract §3.8).

    No CDN, no external resources — the data and the chart script are embedded.
    Returns the file path (str) or None on failure (callers add the note).
    Read-only analysis output; never executes anything.
    """
    try:
        symbol = str(symbol).strip().upper() or "UNKNOWN"
        if not isinstance(payoff_dict, dict):
            return None
        pts = payoff_dict.get("points") or []
        strategy = payoff_dict.get("strategy") or "payoff"
        if path is None:
            stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
            path = config.CHART_DIR / f"{symbol}_{strategy}_{stamp}.html"
        path = Path(path)
        payload = {
            "symbol": symbol,
            "strategy": strategy,
            "points": [{"spot": p.get("spot"), "pnl": p.get("pnl")} for p in pts],
            "breakevens": payoff_dict.get("breakevens") or [],
            "max_profit": payoff_dict.get("max_profit"),
            "max_loss": payoff_dict.get("max_loss"),
            "net_premium": payoff_dict.get("net_premium"),
            "premium_missing": bool(payoff_dict.get("premium_missing")),
            "note": payoff_dict.get("note") or "",
        }
        data_js = json.dumps(payload)
        html = _PAYOFF_HTML_TEMPLATE.replace(
            "__PAYOFF_DATA__", data_js
        ).replace("__TITLE__", f"{symbol} {strategy}").replace(
            "__CHAIN__", _chain_text(origin))
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(html, encoding="utf-8")
        return str(path)
    except Exception:  # noqa: BLE001 — render failure degrades to None
        return None


_PAYOFF_HTML_TEMPLATE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>__TITLE__ payoff — StockLens (analysis only)</title>
<style>
  :root { color-scheme: dark; }
  body { margin: 0; background: #0d1117; color: #e6edf3;
         font-family: system-ui, -apple-system, sans-serif; }
  .wrap { max-width: 960px; margin: 0 auto; padding: 16px; }
  h1 { font-size: 1.1rem; margin: 8px 0 2px; }
  .sub { color: #8b949e; font-size: 0.8rem; margin-bottom: 12px; }
  .warn { background: #3d2e00; border: 1px solid #9e6a03; color: #f0c000;
          padding: 8px 10px; border-radius: 6px; font-size: 0.8rem; margin: 8px 0; }
  svg { width: 100%; height: auto; background: #010409; border-radius: 8px;
        border: 1px solid #30363d; }
  .note { color: #8b949e; font-size: 0.75rem; margin-top: 10px; }
</style>
</head>
<body>
<div class="wrap">
  <h1 id="title">Payoff</h1>
  <div class="sub">StockLens — analysis only, never trade execution.
    Calculated from __CHAIN__.</div>
  <div id="warn" class="warn" style="display:none">premium_missing: at least
    one leg has no premium — payoff not computed.</div>
  <svg id="chart" viewBox="0 0 900 420" role="img" aria-label="Payoff chart"></svg>
  <div class="note" id="note"></div>
</div>
<script>
(function () {
  var P = __PAYOFF_DATA__;
  document.getElementById("title").textContent =
    P.symbol + " — " + P.strategy + " payoff";
  if (P.premium_missing) document.getElementById("warn").style.display = "block";
  document.getElementById("note").textContent = P.note || "";
  var svg = document.getElementById("chart");
  var W = 900, H = 420, mL = 60, mR = 20, mT = 20, mB = 40;
  var pts = P.points || [];
  if (!pts.length) {
    svg.innerHTML = "<text x='450' y='210' fill='#8b949e' text-anchor='middle'>no payoff data</text>";
    return;
  }
  var xs = pts.map(function (p) { return p.spot; });
  var ys = pts.map(function (p) { return p.pnl; });
  var xMin = Math.min.apply(null, xs), xMax = Math.max.apply(null, xs);
  var yMin = Math.min.apply(null, ys.concat([0]));
  var yMax = Math.max.apply(null, ys.concat([0]));
  if (yMax === yMin) { yMax += 1; yMin -= 1; }
  function X(x) { return mL + (x - xMin) / (xMax - xMin) * (W - mL - mR); }
  function Y(y) { return mT + (yMax - y) / (yMax - yMin) * (H - mT - mB); }
  var parts = [];
  // gridlines + y labels
  for (var g = 0; g <= 4; g++) {
    var yv = yMin + (yMax - yMin) * g / 4;
    parts.push("<line x1='" + mL + "' y1='" + Y(yv) + "' x2='" + (W - mR) +
      "' y2='" + Y(yv) + "' stroke='#21262d' stroke-width='1'/>");
    parts.push("<text x='" + (mL - 6) + "' y='" + (Y(yv) + 4) +
      "' fill='#8b949e' font-size='11' text-anchor='end'>" + yv.toFixed(1) + "</text>");
  }
  // zero line
  if (yMin < 0 && yMax > 0) {
    parts.push("<line x1='" + mL + "' y1='" + Y(0) + "' x2='" + (W - mR) +
      "' y2='" + Y(0) + "' stroke='#6e7681' stroke-width='1.5' stroke-dasharray='4 3'/>");
  }
  // x labels
  for (var t = 0; t <= 4; t++) {
    var xv = xMin + (xMax - xMin) * t / 4;
    parts.push("<text x='" + X(xv) + "' y='" + (H - mB + 18) +
      "' fill='#8b949e' font-size='11' text-anchor='middle'>" + xv.toFixed(1) + "</text>");
  }
  // payoff line (positive green, negative red via clip-less two paths)
  var d = pts.map(function (p, i) {
    return (i ? "L" : "M") + X(p.spot).toFixed(2) + " " + Y(p.pnl).toFixed(2);
  }).join(" ");
  parts.push("<path d='" + d + "' fill='none' stroke='#58a6ff' stroke-width='2'/>");
  // breakevens
  (P.breakevens || []).forEach(function (b) {
    parts.push("<line x1='" + X(b) + "' y1='" + mT + "' x2='" + X(b) + "' y2='" + (H - mB) +
      "' stroke='#f78166' stroke-width='1' stroke-dasharray='2 3'/>");
    parts.push("<circle cx='" + X(b) + "' cy='" + Y(0) + "' r='4' fill='#f78166'/>");
    parts.push("<text x='" + X(b) + "' y='" + (mT + 12) +
      "' fill='#f78166' font-size='11' text-anchor='middle'>BE " + b.toFixed(2) + "</text>");
  });
  // summary labels
  var mp = P.max_profit === null ? "unbounded" : P.max_profit.toFixed(2);
  var ml = P.max_loss === null ? "unbounded" : P.max_loss.toFixed(2);
  parts.push("<text x='" + (W - mR) + "' y='" + (mT + 12) +
    "' fill='#3fb950' font-size='11' text-anchor='end'>max profit: " + mp + "</text>");
  parts.push("<text x='" + (W - mR) + "' y='" + (mT + 28) +
    "' fill='#f85149' font-size='11' text-anchor='end'>max loss: " + ml + "</text>");
  svg.innerHTML = parts.join("");
})();
</script>
</body>
</html>
"""


# --------------------------------------------------------------------------- #
# 3.9 options_package (frozen payload)
# --------------------------------------------------------------------------- #
def options_package(symbol: str, expiry=None, include_payoffs=True, fetch=None) -> dict:
    """Assemble the frozen v0.4 §3.9 payload for API/CLI/dashboard.

    Fetches the selected chain through *fetch* (default
    :func:`stocklens.options.market_chains`), then up to 3 additional expiries
    beyond the selected one for the term structure (failures → ``errors``,
    block degrades). ``record_iv_snapshot`` runs for the selected expiry on a
    successful fetch (idempotent per expiry per UTC day). Every block carries
    ``classification``/``data_class``; nothing is fabricated — missing data
    lands in ``errors``/``notes``.
    """
    symbol = str(symbol).strip().upper()
    if not symbol:
        raise ValueError("symbol must be a non-empty string")
    live = fetch is None
    extra_chains: dict = {}
    extra_errors: dict = {}

    errors: list[str] = []
    notes: list[str] = []

    # ---- primary chain fetch ------------------------------------------------ #
    chain = None
    try:
        if live:
            # every chain first, all from one source (v0.8.7 contract §5.3)
            chain, extra_chains, extra_errors = _options.market_chains(symbol, expiry, extra=3)
        else:
            chain = fetch(symbol, expiry)
        if not isinstance(chain, dict):
            chain = None
            errors.append("fetch returned no chain payload")
    except Exception as exc:  # noqa: BLE001 — package degrades block by block
        errors.append(f"chain fetch failed: {exc}")

    if isinstance(chain, dict):
        for e in chain.get("errors") or []:
            errors.append(str(e))

    spot = _num(chain.get("spot")) if isinstance(chain, dict) else None
    selected = chain.get("selected_expiry") if isinstance(chain, dict) else None
    quote_as_of = chain.get("fetched_at_utc") if isinstance(chain, dict) else None

    # ---- calendar (from the same expiry list — no second fetch) -------------- #
    if isinstance(chain, dict) and chain.get("expirations"):
        calendar = _calendar_from_expirations(list(chain["expirations"]), chain)
    else:
        calendar = {
            "expirations": [],
            "nearest": None,
            "note": "expiration list unavailable — calendar not fabricated",
            **_labels("measured", "delayed", "yahoo"),
        }

    # ---- analysis blocks ----------------------------------------------------- #
    analysis = {
        "put_call": None,
        "expected_move": None,
        "max_pain": None,
        "liquidity": None,
        "unusual_activity": None,
        "iv_skew": None,
        "term_structure": None,
        "probabilities": None,
    }
    analyze = None
    if chain is not None:
        try:
            analyze = _options.analyze_chain(chain)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"analyze_chain failed: {exc}")

        if analyze is not None:
            totals = analyze.get("totals") or {}
            analysis["put_call"] = {
                "pcr_volume": totals.get("pcr_volume"),
                "pcr_oi": totals.get("pcr_oi"),
                "call_volume": totals.get("call_volume"),
                "put_volume": totals.get("put_volume"),
                "call_oi": totals.get("call_oi"),
                "put_oi": totals.get("put_oi"),
                "note": (
                    "Put/call ratios from provider volume/OI; denominator 0 → "
                    "None. Intraday OI is stale-by-design (updates once daily "
                    "post-settlement)."
                ),
                **_labels("measured", *_origin(chain)),
            }
            em = dict(analyze.get("expected_move") or {})
            straddle = _num(em.get("atm_straddle_mid"))
            em["low"] = (spot - straddle) if (spot is not None and straddle is not None) else None
            em["high"] = (spot + straddle) if (spot is not None and straddle is not None) else None
            em.update(_labels("calculated", "calculated", "computed"))
            analysis["expected_move"] = em

        for key, fn in (
            ("max_pain", max_pain),
            ("liquidity", liquidity_score),
            ("unusual_activity", unusual_activity),
            ("iv_skew", iv_skew),
            ("probabilities", probabilities),
        ):
            try:
                analysis[key] = fn(chain)
            except Exception as exc:  # noqa: BLE001 — block isolation
                errors.append(f"{key} failed: {exc}")
                analysis[key] = None
    else:
        notes.append("chain unavailable — analysis blocks are None, nothing fabricated")

    # ---- term structure (≤3 extra expiries beyond the selected one) ----------- #
    if chain is not None and selected:
        try:
            expirations = [str(e) for e in (chain.get("expirations") or [])]
            extras = [e for e in expirations if e > selected][:3]
            chains_by_expiry = {selected: chain}
            for e in extras:
                try:
                    if live:
                        if e in extra_errors:
                            raise extra_errors[e]
                        if e in extra_chains:
                            chains_by_expiry[e] = extra_chains[e]
                        continue
                    chains_by_expiry[e] = fetch(symbol, e)
                except Exception as exc:  # noqa: BLE001
                    errors.append(f"term-structure fetch failed for {e}: {exc}")
            if len(chains_by_expiry) >= 2:
                analysis["term_structure"] = term_structure(chains_by_expiry)
            else:
                notes.append(
                    "term structure unavailable — fewer than 2 expiries could be fetched"
                )
        except Exception as exc:  # noqa: BLE001
            errors.append(f"term structure failed: {exc}")

    # ---- IV snapshot log (record selected expiry, then read) ------------------- #
    if chain is not None:
        record_iv_snapshot(chain, notes=notes)
    try:
        iv_history = iv_snapshot_log(symbol, source=_origin(chain)[1])
    except Exception as exc:  # noqa: BLE001
        iv_history = {
            "snapshots": [],
            "count": 0,
            "note": f"snapshot log unreadable: {exc}",
            **_labels("historical", "historical", "local-snapshots"),
        }

    # ---- payoffs --------------------------------------------------------------- #
    payoffs = None
    if include_payoffs:
        if chain is not None:
            payoff_notes: list[str] = []
            payoffs = _payoffs_from_chain(chain, notes=payoff_notes)
            notes.extend(payoff_notes)
        else:
            notes.append("payoffs unavailable — chain fetch failed")

    data_class, source = _origin(chain)
    notes.append(
        ("Schwab quotes, marked real-time by Schwab" if data_class == "live"
         else "Schwab quotes, delayed or not marked" if source == "schwab"
         else "Provider quotes are delayed up to 15 min") + "; open interest updates once "
        "daily post-settlement (intraday OI is stale-by-design). Analysis "
        "only — this payload never places, routes or executes trades."
    )

    return {
        "symbol": symbol,
        "generated_at_utc": _utcnow(),
        "source": source,
        "data_class": data_class,
        **({"fallback": chain["fallback"]} if chain and chain.get("fallback") else {}),
        "spot": spot,
        "quote_as_of_utc": quote_as_of,
        "selected_expiry": selected,
        "calendar": calendar,
        "chain": chain,
        "analysis": analysis,
        "iv_history": iv_history,
        "payoffs": payoffs,
        "errors": errors,
        "notes": notes,
        "assumptions": _for_source({
            k: _options.ASSUMPTIONS[k]
            for k in _ASSUMPTIONS_SUBSET_KEYS
            if k in _options.ASSUMPTIONS
        }, chain),
        "classification_legend": _for_source(CLASSIFICATION_LEGEND, chain),
    }