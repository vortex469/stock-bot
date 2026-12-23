"""Options-chain analytics for stocklens.

Deterministic Black-Scholes math (European-style, closed forms via math.erf),
provider-IV validation, liquidity flagging, put/call ratios, market-implied
expected move, per-expiry analysis and lognormal ITM probabilities.

Rules:
- Never fabricate data: missing IV/bid/ask become None plus explicit warnings.
- Deterministic math only (no LLM, no randomness).
- European-style Black-Scholes assumptions documented in ASSUMPTIONS below.
- Read-only analytics: this module can never place, route, or execute trades.
"""
from __future__ import annotations

import math
import os
import re
import time
from datetime import datetime, timezone

# --------------------------------------------------------------------------- #
# Modeling assumptions (documented, deterministic)
# --------------------------------------------------------------------------- #
ASSUMPTIONS: dict[str, str] = {
    "return_distribution": (
        "Lognormal underlying returns (classic Black-Scholes): log-returns are "
        "normally distributed; no jumps, no fat tails."
    ),
    "implied_volatility": (
        "Constant IV taken as reported by the provider (Yahoo) per contract; no "
        "volatility smile/surface modeling and no IV interpolation."
    ),
    "iv_validity": (
        "IV is used only when 0.01 <= iv <= 5.0; provider garbage (e.g. 0.00001) "
        "is rejected as iv_valid=False and all greeks become None."
    ),
    "exercise_style": (
        "European-style exercise assumed (no early assignment). US-listed options "
        "are American, so prices/greeks are approximations."
    ),
    "risk_free_rate": (
        "Risk-free rate (r) resolution order: STOCKLENS_RISK_FREE env var "
        "(decimal) -> Yahoo ^IRX (13-week T-bill yield / 100, cached 1h) -> "
        "assumed 4.0% default."
    ),
    "dividends": "q = 0: no dividend yield is modeled.",
    "time_to_expiry": (
        "T = (expiry 00:00 UTC - now) in years, as calendar days / 365.25 "
        "(fractional). Contracts with T <= 0 are skipped."
    ),
    "theta_convention": "theta is reported per calendar day (annual theta / 365).",
    "vega_rho_convention": (
        "vega is per 1% (0.01) change in volatility; rho is per 1.0 "
        "(100 percentage-point) change in the risk-free rate."
    ),
    "mid_price": (
        "mid = (bid + ask) / 2 only when both sides are present, positive and "
        "bid <= ask; otherwise None (a non-positive side means no quote). "
        "Never estimated or fabricated."
    ),
    "liquidity_flags": (
        "'wide spread' when spread/mid > 0.10; 'no reported activity' when "
        "volume == 0 and open interest == 0; 'stale/missing quote' when bid/ask "
        "are not both present and positive with ask >= bid."
    ),
    "scope": (
        "Analytics only. This module never places, routes, or executes trades."
    ),
}

_RISK_FREE_DEFAULT = (0.04, "assumed:4.0% default — set STOCKLENS_RISK_FREE to override")
_RF_CACHE: dict = {}  # {'rate': float, 'source': str, 'mono': float}
_RF_CACHE_SECONDS = 3600.0  # 1 hour

_GREEK_KEYS = ("delta", "gamma", "theta", "vega", "rho", "d1", "d2", "prob_itm")
_OCC_DATE_RE = re.compile(r"(\d{6})[CP]")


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


def _iso(v):
    """Timestamp -> ISO string or None. Never fabricates a date."""
    if v is None:
        return None
    try:
        if v != v:  # NaN
            return None
    except (TypeError, ValueError):
        pass
    if hasattr(v, "isoformat"):
        try:
            s = v.isoformat()
        except Exception:
            return None
        return s if s and s != "NaT" else None
    s = str(v)
    return s if s and s != "NaT" else None


def _parse_exp(s):
    """'YYYY-MM-DD' -> aware datetime at 00:00 UTC, else None."""
    if not s:
        return None
    try:
        return datetime.strptime(str(s), "%Y-%m-%d").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _expiry_from_symbol(contract_symbol: str):
    """Parse the OCC-style expiry (YYMMDD) from a contract symbol.

    Deterministic heuristic; returns 'YYYY-MM-DD' or None (caller falls back
    to the chain's selected expiry).
    """
    m = _OCC_DATE_RE.search(contract_symbol or "")
    if not m:
        return None
    digits = m.group(1)
    yy, mm, dd = int(digits[0:2]), int(digits[2:4]), int(digits[4:6])
    if not (1 <= mm <= 12 and 1 <= dd <= 31):
        return None
    return f"20{yy:02d}-{mm:02d}-{dd:02d}"


def _norm_cdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def _norm_pdf(x: float) -> float:
    return math.exp(-0.5 * x * x) / math.sqrt(2.0 * math.pi)


# --------------------------------------------------------------------------- #
# Risk-free rate
# --------------------------------------------------------------------------- #
def get_risk_free_rate() -> tuple[float, str]:
    """Return (rate_decimal, source_string).

    Order: STOCKLENS_RISK_FREE env (decimal) -> cached (1h) Yahoo ^IRX
    (13-week T-bill, quoted in percent, divided by 100) -> assumed 4.0%
    default with an explicit warning source. Network access happens only
    inside this function.
    """
    env = os.environ.get("STOCKLENS_RISK_FREE")
    if env:
        try:
            val = float(env)
            if 0.0 <= val <= 1.0:
                return val, "env:STOCKLENS_RISK_FREE"
        except ValueError:
            pass  # unparseable env value: fall through to cache/network

    now = time.monotonic()
    cached = _RF_CACHE.get("rate")
    if cached is not None and now - _RF_CACHE.get("mono", 0.0) < _RF_CACHE_SECONDS:
        return cached, _RF_CACHE.get("source", "")

    rate: float | None = None
    source = ""
    try:
        import yfinance as yf

        tkr = yf.Ticker("^IRX")
        lp = None
        try:
            lp = _num(tkr.fast_info["last_price"])
        except Exception:
            lp = _num(getattr(tkr.fast_info, "last_price", None))
        if lp is None:
            hist = tkr.history(period="5d")
            if hist is not None and not hist.empty and "Close" in hist.columns:
                lp = _num(hist["Close"].iloc[-1])
        if lp is not None and 0.0 < lp / 100.0 <= 0.20:
            rate = lp / 100.0
            source = "yahoo:^IRX"
    except Exception:
        rate = None

    if rate is None:
        rate, source = _RISK_FREE_DEFAULT

    _RF_CACHE.update({"rate": rate, "source": source, "mono": now})
    return rate, source


# --------------------------------------------------------------------------- #
# Black-Scholes (European, q = 0)
# --------------------------------------------------------------------------- #
def black_scholes(S: float, K: float, T: float, r: float, sigma: float, kind: str) -> dict:
    """Closed-form European Black-Scholes price and greeks (q = 0).

    Returns {price, delta, gamma, theta (per calendar day), vega (per 1% vol),
    rho (per 1.0 rate change), d1, d2, prob_itm, source, fetched_at_utc}.
    Raises ValueError on non-positive S/K/T/sigma or unknown kind.
    """
    kind = str(kind).lower()
    if kind not in ("call", "put"):
        raise ValueError(f"kind must be 'call' or 'put', got {kind!r}")
    S, K, T, r, sigma = float(S), float(K), float(T), float(r), float(sigma)
    if S <= 0 or K <= 0 or T <= 0 or sigma <= 0:
        raise ValueError(
            f"S, K, T, sigma must be positive (got S={S}, K={K}, T={T}, sigma={sigma})"
        )

    sqT = math.sqrt(T)
    d1 = (math.log(S / K) + (r + 0.5 * sigma * sigma) * T) / (sigma * sqT)
    d2 = d1 - sigma * sqT
    df = math.exp(-r * T)  # discount factor e^{-rT}
    pdf1 = _norm_pdf(d1)

    if kind == "call":
        price = S * _norm_cdf(d1) - K * df * _norm_cdf(d2)
        delta = _norm_cdf(d1)
        theta_annual = -S * pdf1 * sigma / (2.0 * sqT) - r * K * df * _norm_cdf(d2)
        rho = K * T * df * _norm_cdf(d2)
        prob_itm = _norm_cdf(d2)
    else:
        price = K * df * _norm_cdf(-d2) - S * _norm_cdf(-d1)
        delta = _norm_cdf(d1) - 1.0
        theta_annual = -S * pdf1 * sigma / (2.0 * sqT) + r * K * df * _norm_cdf(-d2)
        rho = -K * T * df * _norm_cdf(-d2)
        prob_itm = _norm_cdf(-d2)

    gamma = pdf1 / (S * sigma * sqT)
    vega = S * pdf1 * sqT * 0.01  # per 1% (0.01) change in volatility

    return {
        "price": price,
        "delta": delta,
        "gamma": gamma,
        "theta": theta_annual / 365.0,  # per calendar day
        "vega": vega,
        "rho": rho,
        "d1": d1,
        "d2": d2,
        "prob_itm": prob_itm,
        "source": "computed",
        "fetched_at_utc": _utcnow(),
    }


# --------------------------------------------------------------------------- #
# Chain fetch (Yahoo via yfinance)
# --------------------------------------------------------------------------- #
def _build_contract(row: dict, kind: str, spot, T, r) -> dict | None:
    cs = row.get("contractSymbol")
    if not cs:
        return None
    strike = _num(row.get("strike"))
    bid = _num(row.get("bid"))
    ask = _num(row.get("ask"))
    iv = _num(row.get("impliedVolatility"))

    mid = None
    if bid is not None and ask is not None and bid > 0 and ask > 0 and bid <= ask:
        mid = (bid + ask) / 2.0
    quote_valid = bool(
        bid is not None and ask is not None and bid > 0 and ask > 0 and ask >= bid
    )
    iv_valid = bool(iv is not None and 0.01 <= iv <= 5.0)

    itm = None
    intrinsic = None
    moneyness = None
    if spot is not None and spot > 0 and strike is not None and strike > 0:
        itm = bool(spot > strike) if kind == "call" else bool(spot < strike)
        intrinsic = max(spot - strike, 0.0) if kind == "call" else max(strike - spot, 0.0)
        moneyness = spot / strike
    time_value = None if (mid is None or intrinsic is None) else mid - intrinsic

    greeks = {k: None for k in _GREEK_KEYS}
    if (
        spot is not None
        and spot > 0
        and strike is not None
        and strike > 0
        and iv_valid
        and T is not None
        and T > 0
        and r is not None
    ):
        try:
            bs = black_scholes(spot, strike, T, r, iv, kind)
            for k in _GREEK_KEYS:
                greeks[k] = bs[k]
        except (ValueError, OverflowError):
            pass

    volume = _num(row.get("volume"))
    oi = _num(row.get("openInterest"))
    spread = None if (bid is None or ask is None) else ask - bid
    spread_pct = None if (spread is None or mid is None or mid <= 0) else spread / mid

    warnings: list[str] = []
    if spread_pct is not None and spread_pct > 0.10:
        warnings.append("wide spread")
    if (volume or 0) == 0 and (oi or 0) == 0:
        warnings.append("no reported activity")
    if not quote_valid:
        warnings.append("stale/missing quote")

    return {
        "contract_symbol": str(cs),
        "type": kind,
        "strike": strike,
        "bid": bid,
        "ask": ask,
        "mid": mid,
        "last_price": _num(row.get("lastPrice")),
        "last_trade_date": _iso(row.get("lastTradeDate")),
        "volume": volume,
        "open_interest": oi,
        "implied_volatility": iv,
        "iv_valid": iv_valid,
        "quote_valid": quote_valid,
        "in_the_money": itm,
        "intrinsic_value": intrinsic,
        "time_value": time_value,
        "moneyness": moneyness,
        **greeks,
        "liquidity": {
            "spread": spread,
            "spread_pct_of_mid": spread_pct,
            "warnings": warnings,
        },
    }


def _rows_to_contracts(df, kind: str, spot, T, r) -> list[dict]:
    if df is None:
        return []
    try:
        rows = df.to_dict("records")
    except Exception:
        return []
    out = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        c = _build_contract(row, kind, spot, T, r)
        if c is not None:
            out.append(c)
    return out


def fetch_chain(symbol: str, expiry: str | None = None) -> dict:
    """Fetch an options chain from Yahoo Finance (via yfinance).

    Returns {'source': 'yahoo', 'fetched_at_utc', 'symbol', 'spot',
    'risk_free_rate', 'rf_source', 'expirations', 'selected_expiry',
    'contracts', 'errors'}. `selected_expiry` is the requested expiry when it
    returns data, otherwise the nearest non-expired expiration with data
    (an expiration whose listed date has been reached at 00:00 UTC counts as
    expired even when Yahoo still returns a frame for it). Missing values
    are None with explicit warnings — never fabricated.
    """
    import yfinance as yf

    symbol = symbol.upper()
    out: dict = {
        "source": "yahoo",
        "fetched_at_utc": _utcnow(),
        "symbol": symbol,
        "spot": None,
        "risk_free_rate": None,
        "rf_source": "",
        "expirations": [],
        "selected_expiry": None,
        "contracts": [],
        "errors": [],
    }

    r, rf_src = get_risk_free_rate()
    out["risk_free_rate"] = r
    out["rf_source"] = rf_src

    try:
        tkr = yf.Ticker(symbol)
    except Exception as exc:  # noqa: BLE001
        out["errors"].append(f"could not create ticker for {symbol}: {exc}")
        return out

    expirations: list[str] = []
    try:
        expirations = [str(e) for e in (tkr.options or ())]
    except Exception as exc:  # noqa: BLE001
        out["errors"].append(f"expiration list unavailable: {exc}")
    out["expirations"] = expirations

    if expiry:
        if expiry not in expirations:
            out["errors"].append(
                f"requested expiry {expiry} not among available expirations"
            )
        candidates = [expiry] + [e for e in expirations if e != expiry]
    else:
        candidates = list(expirations)

    selected = None
    calls = puts = None
    underlying: dict = {}
    now = datetime.now(timezone.utc)
    expired_seen: list[str] = []
    for date in candidates:
        try:
            oc = tkr.option_chain(date)
            c = getattr(oc, "calls", None)
            p = getattr(oc, "puts", None)
            u = getattr(oc, "underlying", None) or {}
        except Exception as exc:  # noqa: BLE001
            out["errors"].append(f"option_chain({date}) failed: {exc}")
            continue
        exp_dt = _parse_exp(date)
        if exp_dt is not None and exp_dt <= now:
            # Listed date already reached (00:00 UTC cutoff): Yahoo may still
            # return a frame, but T <= 0 makes it unusable. Fall through to
            # the next expiration instead of returning an empty chain.
            expired_seen.append(date)
            continue
        if (c is not None and not c.empty) or (p is not None and not p.empty):
            selected, calls, puts, underlying = date, c, p, u
            break
    out["selected_expiry"] = selected
    if selected is None:
        if expirations:
            msg = "no expiration returned contract data"
            if expired_seen:
                msg += f" (expired expirations skipped: {', '.join(expired_seen)})"
            out["errors"].append(msg)
        return out

    spot = (
        _num(underlying.get("regularMarketPrice"))
        if isinstance(underlying, dict)
        else None
    )
    if spot is None:
        try:
            spot = _num(tkr.fast_info["last_price"])
        except Exception:
            spot = None
    out["spot"] = spot
    if spot is None:
        out["errors"].append(
            "spot price unavailable (option-chain quote and fast_info both empty)"
        )

    exp_dt = _parse_exp(selected)
    if exp_dt is None:
        out["errors"].append(f"could not parse expiry date '{selected}'")
        return out
    T = (exp_dt - datetime.now(timezone.utc)).total_seconds() / 86400.0 / 365.25
    if T <= 0:
        out["errors"].append(
            f"selected expiry {selected} is already expired (T <= 0); contracts skipped"
        )
        return out

    out["contracts"] = _rows_to_contracts(
        calls, "call", spot, T, r
    ) + _rows_to_contracts(puts, "put", spot, T, r)
    return out


# --------------------------------------------------------------------------- #
# Schwab first, when connected (docs/v087-contract.md §5.3)
# --------------------------------------------------------------------------- #
def _schwab_chain(symbol: str, expiry: str, listed: list[str]) -> dict:
    """One expiration from Schwab in the shape of :func:`fetch_chain`."""
    from . import schwab_data

    got = schwab_data.chain(symbol, expiry)
    r, rf_src = get_risk_free_rate()
    T = (_parse_exp(expiry) - datetime.now(timezone.utc)).total_seconds() / 86400.0 / 365.25
    contracts = [c for kind, rows in (("call", got["calls"]), ("put", got["puts"]))
                 for row in rows if (c := _build_contract(row, kind, got["spot"], T, r)) is not None]
    contracts.sort(key=lambda c: (c["type"], c["strike"] or 0.0))
    left_out = got["left_out"]
    return {
        "source": "schwab", "delay": got["delay"], "fetched_at_utc": got["fetched_at_utc"],
        "symbol": symbol, "spot": got["spot"], "risk_free_rate": r, "rf_source": rf_src,
        "expirations": list(listed), "selected_expiry": expiry, "contracts": contracts,
        "errors": [f"{left_out} non-standard contract(s) left out"] if left_out else [],
    }


def market_chains(symbol: str, expiry: str | None = None, extra: int = 0) -> tuple[dict, dict, dict]:
    """(chain, {expiry: chain} of up to ``extra`` later expirations, {expiry:
    error}). All chains come from ONE source: if Schwab fails for any of them,
    all are fetched from Yahoo and the first carries ``fallback``."""
    from . import schwab, schwab_data

    symbol = symbol.upper()
    reason = None
    if schwab_data.schwab_symbol(symbol) and schwab.configured():
        try:
            listed = schwab_data.expirations(symbol)
            now = datetime.now(timezone.utc)
            usable = [e for e in listed if (d := _parse_exp(e)) is not None and d > now]
            first = expiry or (usable[0] if usable else None)
            if first not in usable:
                raise schwab.SchwabError("no_data")
            later = [e for e in usable if e > first][:extra]
            return (_schwab_chain(symbol, first, listed),
                    {e: _schwab_chain(symbol, e, listed) for e in later}, {})
        except schwab.SchwabError as exc:
            reason = exc.code
    chain = fetch_chain(symbol, expiry)
    if reason and reason != "not_configured":
        chain["fallback"] = schwab_data.fallback_note(reason)
    extras, errors = {}, {}
    selected = chain.get("selected_expiry")
    for e in [e for e in chain.get("expirations") or [] if selected and e > selected][:extra]:
        try:
            extras[e] = fetch_chain(symbol, e)
        except Exception as exc:  # noqa: BLE001 — the term structure degrades
            errors[e] = exc
    return chain, extras, errors


def market_chain(symbol: str, expiry: str | None = None) -> dict:
    """One chain: Schwab when connected, otherwise :func:`fetch_chain`."""
    return market_chains(symbol, expiry)[0]


# --------------------------------------------------------------------------- #
# Chain analysis (deterministic aggregation; no network)
# --------------------------------------------------------------------------- #
def analyze_chain(chain: dict) -> dict:
    """Aggregate a fetch_chain payload into analytics.

    Greeks/IV statistics use quote_valid AND iv_valid contracts only;
    volumes/open interest use all contracts. Put/call ratios are None when
    the denominator is 0. No network access.
    """
    contracts = [c for c in (chain.get("contracts") or []) if isinstance(c, dict)]
    spot = _num(chain.get("spot"))
    r = _num(chain.get("risk_free_rate"))
    if r is None:
        r = 0.0
    selected = chain.get("selected_expiry")
    warnings: list[str] = []

    # --- totals over ALL contracts ------------------------------------- #
    call_volume = put_volume = 0.0
    call_oi = put_oi = 0.0
    for c in contracts:
        t = c.get("type")
        v = _num(c.get("volume")) or 0.0
        oi = _num(c.get("open_interest")) or 0.0
        if t == "call":
            call_volume += v
            call_oi += oi
        elif t == "put":
            put_volume += v
            put_oi += oi
    pcr_volume = round(put_volume / call_volume, 4) if call_volume else None
    pcr_oi = round(put_oi / call_oi, 4) if call_oi else None
    if contracts and not call_volume:
        warnings.append("no call volume reported — pcr_volume is None")
    if contracts and not call_oi:
        warnings.append("no call open interest reported — pcr_oi is None")

    # --- time to expiry ------------------------------------------------- #
    dte = None
    T = None
    if selected:
        exp_dt = _parse_exp(selected)
        if exp_dt is not None:
            delta = exp_dt - datetime.now(timezone.utc)
            dte = delta.days
            T = delta.total_seconds() / 86400.0 / 365.25
        else:
            warnings.append(f"could not parse selected expiry '{selected}'")
    if spot is None:
        warnings.append(
            "spot unavailable — ATM strike, expected move and probabilities "
            "are not computable"
        )
    if not contracts:
        warnings.append("chain contains no contracts")

    # --- ATM strike (closest to spot, valid quotes preferred) ----------- #
    atm_strike = None
    if spot is not None and spot > 0:
        strikes = [
            _num(c.get("strike"))
            for c in contracts
            if c.get("quote_valid") and _num(c.get("strike"))
        ]
        if not strikes:
            strikes = [
                _num(c.get("strike")) for c in contracts if _num(c.get("strike"))
            ]
        if strikes:
            atm_strike = min(strikes, key=lambda k: abs(k - spot))

    valid = [c for c in contracts if c.get("quote_valid") and c.get("iv_valid")]
    if contracts and not valid:
        warnings.append(
            "no contracts with both a valid quote and a valid IV — "
            "IV/greek aggregates are unavailable"
        )

    # --- expected move (ATM straddle mid) -------------------------------- #
    expected_move: dict = {
        "atm_straddle_mid": None,
        "atm_strike": atm_strike,
        "pct_of_spot": None,
        "iv_method_spot": None,
        "days_to_expiry": dte,
        "note": (
            "The mid price of the at-the-money straddle (call + put at the "
            "strike closest to spot) approximates the market-implied expected "
            "move over the option's life under the lognormal assumption (see "
            "ASSUMPTIONS). It is a model estimate, not a forecast."
        ),
    }
    iv_method_spot = None
    if atm_strike is not None and spot is not None and spot > 0:
        c_atm = next(
            (
                c
                for c in valid
                if c.get("type") == "call"
                and _num(c.get("strike")) == atm_strike
                and _num(c.get("mid")) is not None
            ),
            None,
        )
        p_atm = next(
            (
                c
                for c in valid
                if c.get("type") == "put"
                and _num(c.get("strike")) == atm_strike
                and _num(c.get("mid")) is not None
            ),
            None,
        )
        if c_atm is not None and p_atm is not None:
            straddle = _num(c_atm["mid"]) + _num(p_atm["mid"])
            expected_move["atm_straddle_mid"] = straddle
            expected_move["pct_of_spot"] = straddle / spot
            ivs = [
                iv
                for iv in (
                    _num(c_atm.get("implied_volatility")),
                    _num(p_atm.get("implied_volatility")),
                )
                if iv
            ]
            if ivs:
                iv_method_spot = sum(ivs) / len(ivs)
                expected_move["iv_method_spot"] = iv_method_spot
        else:
            warnings.append(
                "no fully quoted ATM straddle — expected move not computable"
            )

    # --- lognormal ITM probabilities ------------------------------------- #
    probabilities: dict = {
        "prob_above_atm_strike": None,
        "prob_below_atm_strike": None,
        "method": "lognormal with provider IV (see ASSUMPTIONS)",
    }
    if (
        spot is not None
        and spot > 0
        and atm_strike is not None
        and atm_strike > 0
        and iv_method_spot
        and T is not None
        and T > 0
    ):
        sigma = iv_method_spot
        d2 = (math.log(spot / atm_strike) + (r - 0.5 * sigma * sigma) * T) / (
            sigma * math.sqrt(T)
        )
        probabilities["prob_above_atm_strike"] = _norm_cdf(d2)
        probabilities["prob_below_atm_strike"] = _norm_cdf(-d2)
    elif atm_strike is not None and spot is not None:
        warnings.append(
            "ATM IV unavailable — lognormal probabilities not computable"
        )

    # --- per-expiry analysis ---------------------------------------------- #
    groups: dict[str, list] = {}
    for c in contracts:
        e = _expiry_from_symbol(str(c.get("contract_symbol") or "")) or selected or "unknown"
        groups.setdefault(e, []).append(c)
    expiry_analysis = []
    for e in sorted(groups):
        cs = groups[e]
        d = None
        ed = _parse_exp(e)
        if ed is not None:
            d = (ed - datetime.now(timezone.utc)).days
        atm_iv = None
        if spot is not None and spot > 0:
            vc = [
                c
                for c in cs
                if c.get("quote_valid")
                and c.get("iv_valid")
                and _num(c.get("implied_volatility"))
                and _num(c.get("strike"))
            ]
            if vc:
                nearest = min(vc, key=lambda c: abs(_num(c["strike"]) - spot))
                same = [
                    c for c in vc if _num(c.get("strike")) == _num(nearest["strike"])
                ]
                ivs = [_num(c.get("implied_volatility")) for c in same]
                atm_iv = sum(ivs) / len(ivs)
        expiry_analysis.append(
            {
                "expiry": e,
                "dte": d,
                "atm_iv": atm_iv,
                "call_count": sum(1 for c in cs if c.get("type") == "call"),
                "put_count": sum(1 for c in cs if c.get("type") == "put"),
            }
        )

    # --- data quality & liquidity ------------------------------------------ #
    total = len(contracts)
    qv = sum(1 for c in contracts if c.get("quote_valid"))
    ivv = sum(1 for c in contracts if c.get("iv_valid"))
    stale_pct = round(100.0 * (total - qv) / total, 1) if total else 0.0
    data_quality = {
        "contracts_total": total,
        "quote_valid": qv,
        "iv_valid": ivv,
        "stale_quote_pct": stale_pct,
    }

    offenders = [c for c in contracts if (c.get("liquidity") or {}).get("warnings")]

    def _sort_key(c):
        pct = (c.get("liquidity") or {}).get("spread_pct_of_mid")
        return (pct is None, -(pct if pct is not None else 0.0))

    offenders.sort(key=_sort_key)
    liquidity_warnings = []
    for c in offenders[:10]:
        liq = c.get("liquidity") or {}
        pct = liq.get("spread_pct_of_mid")
        suffix = f" (spread {pct * 100:.1f}% of mid)" if pct is not None else ""
        liquidity_warnings.append(
            f"{c.get('contract_symbol')}: {', '.join(liq.get('warnings') or [])}{suffix}"
        )

    return {
        "totals": {
            "call_volume": call_volume,
            "put_volume": put_volume,
            "call_oi": call_oi,
            "put_oi": put_oi,
            "pcr_volume": pcr_volume,
            "pcr_oi": pcr_oi,
        },
        "expected_move": expected_move,
        "probabilities": probabilities,
        "assumptions": ASSUMPTIONS,
        "expiry_analysis": expiry_analysis,
        "data_quality": data_quality,
        "liquidity_warnings": liquidity_warnings,
        "warnings": warnings,
        "symbol": chain.get("symbol"),
        "source": chain.get("source", "yahoo"),
        "fetched_at_utc": chain.get("fetched_at_utc"),
    }


# --------------------------------------------------------------------------- #
# Report
# --------------------------------------------------------------------------- #
def _fmt(v, pct: bool = False) -> str:
    v = _num(v)
    if v is None:
        return "—"
    if pct:
        return f"{v * 100:.1f}%"
    return f"{v:,.2f}"


def format_report(chain: dict, analysis: dict) -> str:
    """Concise markdown report of a chain + its analysis, with the
    ASSUMPTIONS/uncertainty disclaimer and data-quality labels."""
    symbol = chain.get("symbol") or "?"
    spot = _num(chain.get("spot"))
    em = analysis.get("expected_move") or {}
    probs = analysis.get("probabilities") or {}
    tot = analysis.get("totals") or {}
    dq = analysis.get("data_quality") or {}
    L: list[str] = []

    L.append(f"# Options chain — {symbol}")
    L.append(
        f"_Source: {chain.get('source', 'yahoo')} — fetched "
        f"{chain.get('fetched_at_utc')} — risk-free rate "
        f"{_fmt(chain.get('risk_free_rate'), pct=True)} ({chain.get('rf_source') or 'unknown source'})_"
    )
    L.append("")
    L.append(
        f"**Spot:** {_fmt(spot)}  |  **Expiry:** {chain.get('selected_expiry') or '—'}"
        f"  |  **DTE:** {em.get('days_to_expiry') if em.get('days_to_expiry') is not None else '—'}"
    )
    L.append("")

    L.append("## Market-implied expected move")
    L.append(
        f"- ATM strike: **{_fmt(em.get('atm_strike'))}**"
        f"  |  ATM straddle mid: **{_fmt(em.get('atm_straddle_mid'))}**"
        f"  |  **{_fmt(em.get('pct_of_spot'), pct=True)}** of spot"
    )
    L.append(f"- ATM IV used: {_fmt(em.get('iv_method_spot'), pct=True)}")
    L.append(f"- {em.get('note', '')}")
    L.append("")

    L.append("## Lognormal ITM probabilities (to expiry)")
    L.append(
        f"- P(S_T > ATM strike): **{_fmt(probs.get('prob_above_atm_strike'), pct=True)}**"
        f"  |  P(S_T ≤ ATM strike): **{_fmt(probs.get('prob_below_atm_strike'), pct=True)}**"
    )
    L.append(f"- Method: {probs.get('method', 'lognormal with provider IV (see ASSUMPTIONS)')}")
    L.append("")

    L.append("## Put/call ratios")
    L.append(
        f"- Volume PCR: **{tot.get('pcr_volume') if tot.get('pcr_volume') is not None else '— (no call volume)'}**"
        f"  |  OI PCR: **{tot.get('pcr_oi') if tot.get('pcr_oi') is not None else '— (no call OI)'}**"
    )
    L.append(
        f"- Call vol/OI: {_fmt(tot.get('call_volume'))} / {_fmt(tot.get('call_oi'))}"
        f"  |  Put vol/OI: {_fmt(tot.get('put_volume'))} / {_fmt(tot.get('put_oi'))}"
    )
    L.append("")

    L.append("## Data quality")
    L.append(
        f"- Contracts: {dq.get('contracts_total', 0)}"
        f"  |  valid quotes: {dq.get('quote_valid', 0)}"
        f"  |  valid IV: {dq.get('iv_valid', 0)}"
        f"  |  stale/missing-quote share: **{_fmt(dq.get('stale_quote_pct'))}%**"
    )
    if analysis.get("warnings"):
        L.append("- Warnings:")
        for w in analysis["warnings"]:
            L.append(f"  - {w}")
    L.append("")

    if analysis.get("expiry_analysis"):
        L.append("## Expiry analysis")
        L.append("| Expiry | DTE | ATM IV | Calls | Puts |")
        L.append("|---|---|---|---|---|")
        for row in analysis["expiry_analysis"]:
            L.append(
                f"| {row.get('expiry')} | {row.get('dte') if row.get('dte') is not None else '—'}"
                f" | {_fmt(row.get('atm_iv'), pct=True)}"
                f" | {row.get('call_count', 0)} | {row.get('put_count', 0)} |"
            )
        L.append("")

    if analysis.get("liquidity_warnings"):
        L.append("## Liquidity warnings (top offenders)")
        for w in analysis["liquidity_warnings"]:
            L.append(f"- {w}")
        L.append("")

    contracts = sorted(
        chain.get("contracts") or [],
        key=lambda c: (_num(c.get("open_interest")) or 0) + (_num(c.get("volume")) or 0),
        reverse=True,
    )[:15]
    if contracts:
        L.append("## Contracts (top 15 by open interest + volume)")
        L.append("| Contract | Type | Strike | Bid | Ask | Mid | IV | OI | Vol | Delta | P(ITM) |")
        L.append("|---|---|---|---|---|---|---|---|---|---|---|")
        for c in contracts:
            L.append(
                f"| {c.get('contract_symbol')} | {c.get('type')} | {_fmt(c.get('strike'))}"
                f" | {_fmt(c.get('bid'))} | {_fmt(c.get('ask'))} | {_fmt(c.get('mid'))}"
                f" | {_fmt(c.get('implied_volatility'), pct=True)}"
                f"{'' if c.get('iv_valid') else ' ⚠'}"
                f" | {_fmt(c.get('open_interest'))} | {_fmt(c.get('volume'))}"
                f" | {_fmt(c.get('delta'))} | {_fmt(c.get('prob_itm'), pct=True)} |"
            )
        L.append("")

    L.append("## Assumptions, uncertainty & disclaimer")
    for k, v in ASSUMPTIONS.items():
        L.append(f"- **{k}:** {v}")
    L.append("")
    L.append(
        "All figures are deterministic model estimates computed from public "
        "(possibly delayed) provider data — not investment advice. Options can "
        "expire worthless and carry substantial risk. This module performs "
        "analysis only; it never places, routes, or executes trades."
    )
    return "\n".join(L)