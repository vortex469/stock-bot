"""``stocklens schwab login | status | logout | check`` (contract
docs/v087-contract.md §3.2, §7.3).

login, logout and check run only in the owner's interactive terminal. Nothing
here prints a key, a token, the redirect address or a raw reply (the login
address does contain the app key; OAuth needs it there).
"""
from __future__ import annotations

import getpass
import math
import secrets
import statistics
import sys
from datetime import datetime, timedelta, timezone

from . import schwab, schwab_data
from .schwab import SchwabError

# U7: 25 symbols in one request, the check's own three included
SYMBOLS = ("AAPL", "SPY", "BRK.B", "MSFT", "NVDA", "AMZN", "GOOGL", "META", "TSLA", "JPM", "V", "UNH", "XOM",
           "JNJ", "WMT", "PG", "MA", "HD", "CVX", "KO", "PEP", "COST", "MRK", "VTI", "SCHD")
NEVER_CHECKED = ("U4", "U6")            # this check cannot settle them
ALL_PRESENT = "every contract had a value"      # U15: a valid answer, another run is not needed
OK, WRONG, SKIP = "confirmed", "WRONG", "cannot be checked here"
UNCLEAR = "INCONCLUSIVE"                # U12 on a quiet day: not a failure, but not confirmed either
CLOSE_TOLERANCE = 0.002                 # U12: how far two sources may differ on the same close


def _interactive() -> bool:
    return sys.stdin.isatty() and sys.stdout.isatty()


def run(command: str) -> int:
    if command == "status":
        return _status()
    if not _interactive():
        print(f"error: 'schwab {command}' runs only in your own interactive terminal", file=sys.stderr)
        return 2
    try:
        return {"login": _login, "logout": _logout, "check": _check}[command]()
    except SchwabError as exc:
        print(f"error: {exc}", file=sys.stderr)
        if exc.code in ("login_needed", "expired", "login_failed"):
            print("Run 'stocklens schwab login' to log in again.", file=sys.stderr)
        elif exc.code == "scope_blocked":
            print("Schwab is not used until a login has market-data access only. Check the app's API "
                  "products on the Schwab developer portal, then log in again.", file=sys.stderr)
        return 3 if exc.code == "scope_blocked" else 1


def _local(ts: float) -> str:
    return datetime.fromtimestamp(ts).astimezone().strftime("%Y-%m-%d %H:%M %Z")


def _status() -> int:
    s = schwab.status()
    print(f"Schwab: {s['state']}" + (f" ({s['reason']})" if s["reason"] else ""))
    if s["login_expires_at_utc"]:
        left = f"{s['days_left']} days" if s["days_left"] else f"{s['hours_left']} hours"
        print(f"login expires: {_local(datetime.fromisoformat(s['login_expires_at_utc']).timestamp())} ({left} left)")
    if s["paused_until_utc"]:
        print(f"paused until: {s['paused_until_utc']}")
    if s["last_success_utc"]:
        print(f"last success: {s['last_success_utc']}")
    if s["last_failure"]:
        print(f"last failure: {schwab.MESSAGES.get(s['last_failure']['code'])} at {s['last_failure']['at_utc']}")
    return 0


def _login() -> int:
    creds = schwab.credentials()
    state = secrets.token_urlsafe(24)
    print("1. Open this address in your browser and log in at Schwab:\n")
    print(schwab.authorize_url(creds, state))
    print("\n2. Your browser then shows an error page at your callback address. That is expected.")
    print("3. Copy the full address from the address bar and paste it here (it stays hidden).\n")
    expires = schwab.finish_login(creds, state, getpass.getpass("Address: "))
    print(f"Connected. Login expires on {_local(expires)}.")
    return 0


def _logout() -> int:
    if input("Delete the Schwab login from this computer? [y/N] ").strip().lower() not in ("y", "yes"):
        print("Nothing changed.")
        return 0
    print("Logged out." if schwab.logout() else "There was no Schwab login.")
    return 0


# --------------------------------------------------------------------------- #
# the live check
# --------------------------------------------------------------------------- #
def _times(reply: dict) -> list[datetime]:
    from .monitor import NY

    found = [schwab_data._time(c.get("datetime")) for c in reply.get("candles") or [] if isinstance(c, dict)]
    return sorted(t.astimezone(NY) for t in found if t)


def _yahoo_daily(symbol: str) -> dict:
    """{date: (close adjusted for splits only, close adjusted for both)}."""
    from . import data

    split = data.fetch_history(symbol, "1d", period="1y", auto_adjust=False)["df"]["close"]
    both = data.fetch_history(symbol, "1d", period="1y")["df"]["close"]
    return {d.date(): (float(split[d]), float(both[d])) for d in split.index.intersection(both.index)}


def _check() -> int:
    token = schwab.renew(used=schwab.ready()["access_token"])       # reads the scope; stops if it is wider
    minutes = token["expires_in"] / 60 if token.get("expires_in") else None
    replies, failed = {}, {}

    def ask(label, endpoint, params):
        try:
            replies[label] = schwab.get(endpoint, params)
        except SchwabError as exc:
            if exc.code == "scope_blocked":
                raise
            failed[label] = exc.code

    now = datetime.now(timezone.utc)
    ask("quotes", "quotes", schwab_data.quote_params([schwab_data.schwab_symbol(s) for s in SYMBOLS]))
    for tf, period in (("1m", "5d"), ("5m", "1mo"), ("15m", "1mo"), ("30m", "1mo")):
        ask(tf, "pricehistory", schwab_data.bars_params("AAPL", tf, period, now))
    default = schwab_data.bars_params("AAPL", "5m", "1d", now)
    default.pop("needExtendedHoursData")
    ask("default hours", "pricehistory", default)
    ask("hourly", "pricehistory", {**schwab_data.bars_params("AAPL", "30m", "5d", now), "frequency": 60})
    ask("daily", "pricehistory", {
        "symbol": "SPY", "periodType": "year", "frequencyType": "daily", "frequency": 1,
        "startDate": int((now - timedelta(days=360)).timestamp() * 1000), "endDate": int(now.timestamp() * 1000)})
    ask("expirations", "expirationchain", {"symbol": "AAPL"})
    listed = [e.get("expirationDate") for e in replies.get("expirations", {}).get("expirationList") or []
              if isinstance(e, dict) and isinstance(e.get("expirationDate"), str)]
    later = sorted(d for d in listed if d > now.date().isoformat())
    wanted = later[min(2, len(later) - 1)][:10] if later else None
    if wanted:
        ask("chain", "chains", schwab_data.chain_params("AAPL", wanted))
    results = _judge(replies, failed, minutes, now, wanted)
    for item, (verdict, why) in results.items():
        print(f"{item:<4}{verdict}" + (f" - {why}" if why else ""))
    wrong = [i for i, (v, _why) in results.items() if v == WRONG]
    unclear = [i for i, (v, _why) in results.items() if v == UNCLEAR]
    unchecked = [i for i, (v, _why) in results.items() if v == SKIP]
    todo = [i for i in unchecked if i not in NEVER_CHECKED and results[i][1] != ALL_PRESENT]
    print(f"\n{len(results) - len(wrong) - len(unclear) - len(unchecked)} confirmed, {len(wrong)} wrong, "
          + (f"{len(unclear)} inconclusive ({', '.join(unclear)}), " if unclear else "") +
          f"{len(unchecked)} not checked ({', '.join(unchecked)}).")
    if wrong:
        print(f"WRONG: {', '.join(wrong)}. The contract needs an amendment before the tag.")
    if unclear:
        print(f"INCONCLUSIVE: {', '.join(unclear)} is not confirmed yet. Run the check again on another day.")
    if todo:
        print(f"NOT COMPLETE: run the check again for {', '.join(todo)}.")
    return 1 if wrong or todo else 0


# Failures that say the address or the request itself is not what we assumed.
_REFUSED = {"refused", "unknown_symbol", "bad_reply"}


def _judge(replies: dict, failed: dict, minutes: float | None, now: datetime, wanted: str | None) -> dict:
    """One verdict per unverified item of the contract."""
    from .monitor import NY, in_regular_session, session_open

    out: dict = {}

    def item(name, needs, test):
        for label in needs:
            if label not in replies:
                code = failed.get(label)
                text = f"{label}: {schwab.MESSAGES.get(code, 'not requested')}"
                out[name] = (WRONG if code in _REFUSED else SKIP, text)
                return
        try:
            good, why = test()
        except Exception as exc:  # noqa: BLE001 — an unexpected shape is a wrong assumption
            good, why = False, f"unexpected format ({type(exc).__name__})"
        out[name] = (good if good == UNCLEAR else SKIP if good is None else OK if good else WRONG, why)

    quotes, chain = replies.get("quotes", {}), replies.get("chain", {})
    spy = quotes.get("SPY") if isinstance(quotes.get("SPY"), dict) else {}
    contracts = [c for side in ("callExpDateMap", "putExpDateMap") for strikes in (chain.get(side) or {}).values()
                 for group in strikes.values() for c in group]

    item("U1", ("quotes", "5m", "expirations", "chain"), lambda: (True, "all five addresses answered"))
    out["U2"] = (OK, "the login matched our state")
    out["U3"] = ((SKIP, "the reply does not say how long the token lasts") if minutes is None else
                 (OK if 20 <= minutes <= 35 else WRONG, f"{minutes:.0f} minutes"))
    out["U4"] = (SKIP, "only time shows this")
    out["U5"] = (OK, "no wider scope in the reply")
    out["U6"] = (SKIP, "not tested by hitting the limit")

    def batch():
        missing = [s for s in SYMBOLS if schwab_data.schwab_symbol(s) not in quotes]
        return not missing, f"{len(SYMBOLS) - len(missing)} of {len(SYMBOLS)} symbols answered"
    item("U7", ("quotes",), batch)

    def adjusted():
        try:
            yahoo = _yahoo_daily("SPY")
        except Exception:  # noqa: BLE001
            return None, "Yahoo did not answer, so there is nothing to compare with"
        days = {t.date(): c["close"] for t, c in zip(_times(replies["daily"]), replies["daily"]["candles"])}
        shared = [d for d in sorted(days) if d in yahoo and abs(yahoo[d][0] / yahoo[d][1] - 1) > 0.004]
        if not shared:
            return None, "no day where the two kinds of closes differ enough"
        split, both = yahoo[shared[0]]
        got = days[shared[0]]
        return abs(got / split - 1) < 0.002, f"SPY {shared[0]}: {got:.2f}; splits only {split:.2f}, both {both:.2f}"
    item("U8", ("daily",), adjusted)

    if failed.get("hourly") in ("refused", "unknown_symbol"):
        out["U9"] = ((OK, "a request for hourly bars is refused") if "30m" in replies else
                     (SKIP, "every request for bars is refused"))
    else:
        def hourly():
            t = _times(replies["hourly"])
            gaps = [(b - a).total_seconds() / 60 for a, b in zip(t, t[1:]) if a.date() == b.date()]
            return not gaps or statistics.median(gaps) != 60, "Schwab sent hourly bars" if gaps else "no bars"
        item("U9", ("hourly",), hourly)
    item("U10", ("quotes",), lambda: (quotes.get("BRK/B", {}).get("symbol") == "BRK/B", ""))
    item("U11", ("quotes", "chain"), lambda: (
        isinstance(spy.get("realtime"), bool) and isinstance(chain.get("isDelayed"), bool),
        f"quote realtime: {spy.get('realtime')}, chain isDelayed: {chain.get('isDelayed')}"))

    def fields():
        try:
            q = schwab_data._parse_quote("SPY", "SPY", spy)
        except SchwabError:
            return False, "the regular price or its time is missing"
        got = q["previous_close"]
        if got is None:
            return False, "no closePrice"
        traded = datetime.fromisoformat(q["quote_time_utc"]).astimezone(NY)
        days = {t.date(): c["close"] for t, c in zip(_times(replies.get("daily", {})),
                                                     replies.get("daily", {}).get("candles", []))}
        earlier = [d for d in days if d < traded.date()]
        if session_open(now) or traded.date() not in days or not earlier:
            return None, "the names exist; run again after 16:00 New York time to test the previous close"
        last, before = days[traded.date()], days[max(earlier)]
        text = f"SPY previous close {got:.2f}; last close {last:.2f}, the one before {before:.2f}"
        if abs(last - before) <= (last + before) * CLOSE_TOLERANCE:
            # the two ranges overlap: one value could count as either close
            return UNCLEAR, (f"SPY moved only {abs(last / before - 1):.2%}, too little to tell the last close from "
                             f"the one before; {text}")
        good = (True if abs(got - before) <= before * CLOSE_TOLERANCE else
                False if abs(got - last) <= last * CLOSE_TOLERANCE else None)
        return good, text + (": near neither, run again another day" if good is None else "")
    item("U12", ("quotes",), fields)

    def hours():
        # early closes do not count here: the app drops those bars itself
        def outside(label):
            return sum(not 9 * 60 + 30 <= t.hour * 60 + t.minute < 16 * 60 for t in _times(replies[label]))
        by_default, off = outside("default hours"), outside("5m")
        return by_default > 0 and off == 0, f"bars outside regular hours: {by_default} by default, {off} switched off"
    item("U13", ("default hours", "5m"), hours)

    def percent():
        ivs = [v for c in contracts if (v := schwab_data._positive(c.get("volatility")))]
        if not ivs:
            return None, "no contract had an implied volatility"
        return statistics.median(ivs) >= 5, f"median AAPL value {statistics.median(ivs):.2f}"
    item("U14", ("chain",), percent)

    def placeholders():
        raw = [c.get("volatility") for c in contracts]
        marks = [v for v in raw if v in ("NaN", -999, "-999", "-999.0")
                 or (isinstance(v, float) and math.isnan(v))]
        strange = [v for v in raw if v not in marks and schwab_data._number(v) is not None
                   and schwab_data._number(v) < 0]
        if strange:
            return False, "other negative values occur"
        return (True, f"{len(marks)} seen") if marks else (None, ALL_PRESENT)
    item("U15", ("chain",), placeholders)

    def reach():
        sessions = len({t.date() for t in _times(replies["1m"]) if in_regular_session(t)})
        first = {tf: _times(replies[tf])[0].date() for tf in ("5m", "15m", "30m")}
        month = all(d <= (now - timedelta(days=26)).date() for d in first.values())
        return sessions >= 5 and month, f"1m: {sessions} sessions; first bars: " + ", ".join(
            f"{tf} {d}" for tf, d in first.items())
    item("U16", ("1m", "5m", "15m", "30m"), reach)

    def dates():
        entries = replies["expirations"]["expirationList"]
        good = schwab_data._parse_expirations(replies["expirations"])
        return len(good) == len({str(e.get("expirationDate")) for e in entries}), f"{len(good)} readable dates"
    item("U17", ("expirations",), dates)

    def one_date():
        got = {k.split(":")[0] for side in ("callExpDateMap", "putExpDateMap") for k in chain.get(side) or {}}
        spot = schwab_data._parse_spot(chain)
        return got == {wanted} and spot is not None, f"asked {wanted}, got {', '.join(sorted(got)) or 'nothing'}"
    item("U18", ("chain",), one_date)
    return out
