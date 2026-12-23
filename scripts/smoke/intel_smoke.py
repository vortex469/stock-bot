"""v0.8 gate 4: integration smoke of the intelligence routes on a TEMP server.

    .venv/bin/python scripts/smoke/intel_smoke.py [--offline]

One process: temp data/config folders (set before stocklens is imported), an
audit hook that refuses any access to the project's real data/charts/reports
folders or the real config dir, and a uvicorn server on a free 127.0.0.1 port
(never 8730; nothing is sent unless THIS process's server reports started).

The ledger is synthetic: 10 PUBLIC symbols bought in the temp folder, never
the owner's ledger. Live providers are used (cold/warm timings against the
§1.1 targets: 10 holdings cold <= 90 s, warm <= 10 s); --offline swaps in the
fixture fetch and skips the timing targets.

Checks: auth on all three routes, login, 200 + section shape, 422 on bad
sections / lookback / start, sections subset, config GET, PUT valid (round
trip) and invalid (400), CSP header on the page, cold and warm timings.
A missed timing target is printed as FAIL and recorded, not ignored.
"""
from __future__ import annotations

import os
import pathlib
import socket
import sys
import tempfile
import threading
import time

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
OFFLINE = "--offline" in sys.argv

tmp = pathlib.Path(tempfile.mkdtemp(prefix="sl-intel-smoke-"))
for sub in ("data", "charts", "reports", "config"):
    (tmp / sub).mkdir()
os.environ["STOCKLENS_DATA_DIR"] = str(tmp / "data")
os.environ["STOCKLENS_CHART_DIR"] = str(tmp / "charts")
os.environ["STOCKLENS_REPORT_DIR"] = str(tmp / "reports")
os.environ["STOCKLENS_CREDENTIALS"] = str(tmp / "config" / "credentials.json")
os.environ["STOCKLENS_DASHBOARD_CONFIG"] = str(tmp / "config" / "dashboard.json")
os.environ["STOCKLENS_SCHWAB_DIR"] = str(tmp / "config")     # never the owner's Schwab login

REAL = tuple(os.path.abspath(p) for p in (
    ROOT / "data", ROOT / "charts", ROOT / "reports",
    pathlib.Path.home() / "stock-analyst" / "data",
    pathlib.Path.home() / ".config" / "stock-analyst"))


def _guard(event, args):
    if event in ("open", "sqlite3.connect", "os.mkdir", "os.remove", "os.rename",
                 "os.replace") and args and isinstance(args[0], (str, bytes, os.PathLike)):
        p = os.path.abspath(os.fsdecode(args[0]))
        if any(p == r or p.startswith(r + os.sep) for r in REAL):
            raise PermissionError(f"intel_smoke isolation: {event} {p}")


sys.addaudithook(_guard)

from stocklens import config  # noqa: E402
from stocklens import portfolio_intel_data as PID  # noqa: E402
from stocklens.portfolio import PortfolioDB  # noqa: E402

assert str(config.data_path("PORTFOLIO_DB")).startswith(str(tmp)), "data folder not isolated"

# 10 public symbols (§6.3 gate 2 list + common large caps / funds)
LEDGER = [("SCHD", 40, 27.0), ("YMAX", 30, 14.0), ("AAPL", 5, 190.0), ("LUNR", 50, 9.0),
          ("SPY", 2, 520.0), ("MSFT", 3, 410.0), ("JNJ", 6, 150.0), ("KO", 10, 62.0),
          ("VTI", 4, 260.0), ("JEPI", 15, 56.0)]
PW = "intel-smoke-pw-123"


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


PORT = _free_port()
assert PORT != 8730
B = f"http://127.0.0.1:{PORT}"
SERVER: dict = {}
RES: list = []


def check(name, ok, detail=""):
    RES.append((name, bool(ok)))
    print(("PASS " if ok else "FAIL ") + name + (f"  [{detail}]" if detail else ""), flush=True)


def serve():
    import uvicorn

    from stocklens.web import auth
    from stocklens.web.app import create_app

    db = PortfolioDB(config.data_path("PORTFOLIO_DB"))
    if OFFLINE:
        from fixtures import portfolio_v08 as F
        import sqlite3
        src = sqlite3.connect(F.build(tmp / "build").path)
        dst = sqlite3.connect(db.path)
        src.backup(dst)
        src.close()
        dst.close()
        PID.DefaultFetch = F.FixtureFetch
        PID.today_utc = lambda: F.AS_OF
    else:
        for i, (sym, q, px) in enumerate(LEDGER):
            db.add_transaction(sym, "BUY", quantity=q, price=px, date=f"2024-0{1 + i % 9}-15")
    auth.set_password(PW)
    server = uvicorn.Server(uvicorn.Config(create_app(), host="127.0.0.1", port=PORT,
                                           log_level="warning"))
    SERVER["s"] = server
    server.run()


def main() -> int:
    t = threading.Thread(target=serve, daemon=True)
    t.start()
    for _ in range(120):
        if (SERVER.get("s") is not None and SERVER["s"].started) or not t.is_alive():
            break
        time.sleep(0.5)
    if not (t.is_alive() and SERVER.get("s") is not None and SERVER["s"].started):
        print(f"FAIL server did not start on {B} — no requests sent")
        return 1
    import requests

    anon = requests.Session()
    for m, path in (("get", "/api/portfolio/intelligence"), ("get", "/api/portfolio/intelligence/config"),
                    ("put", "/api/portfolio/intelligence/config")):
        r = getattr(anon, m)(B + path, json={} if m == "put" else None, timeout=30)
        check(f"auth required {m.upper()} {path}", r.status_code == 401, r.status_code)
    s = requests.Session()
    r = s.post(B + "/api/login", json={"password": PW}, timeout=30)
    check("login", r.status_code == 200, r.status_code)
    r = s.get(B + "/", timeout=30)
    csp = r.headers.get("Content-Security-Policy", "")
    check("CSP intact on page", "default-src" in csp and "'unsafe-eval'" not in csp)

    for q, name in (("?lookback=2y", "bad lookback"), ("?sections=allocation,nope", "unknown section"),
                    ("?sections=", "empty sections"), ("?start=2025-13-01", "bad start date"),
                    ("?start=yesterday", "non-ISO start")):
        r = s.get(B + "/api/portfolio/intelligence" + q, timeout=30)
        check(f"422 {name}", r.status_code == 422, r.status_code)

    t0 = time.monotonic()
    r = s.get(B + "/api/portfolio/intelligence?lookback=3y", timeout=300)
    cold = time.monotonic() - t0
    p = r.json() if r.status_code == 200 else {}
    secs = ("allocation", "concentration", "income", "performance", "risk", "quality")
    check("200 full payload", r.status_code == 200 and all(k in p for k in secs), r.status_code)
    held = len((p.get("allocation") or {}).get("by_holding") or [])
    check("holdings in payload", held == (4 if OFFLINE else len(LEDGER)), held)
    check("package cache ages reported", isinstance(p.get("package_cache_age_seconds"), dict))
    t0 = time.monotonic()
    r2 = s.get(B + "/api/portfolio/intelligence?lookback=3y", timeout=300)
    warm = time.monotonic() - t0
    check("200 warm", r2.status_code == 200, r2.status_code)
    if not OFFLINE:
        check("cold <= 90 s (§1.1, 10 holdings)", cold <= 90, f"{cold:.1f}s")
        check("warm <= 10 s (§1.1, package cache)", warm <= 10, f"{warm:.1f}s")
    r = s.get(B + "/api/portfolio/intelligence?sections=allocation,concentration&lookback=1y", timeout=300)
    pp = r.json() if r.status_code == 200 else {}
    check("sections subset", r.status_code == 200 and pp.get("allocation") and pp.get("income") is None,
          r.status_code)

    r = s.get(B + "/api/portfolio/intelligence/config", timeout=30)
    cfg = r.json() if r.status_code == 200 else {}
    check("config GET", r.status_code == 200 and cfg.get("thresholds") and cfg.get("defaults"))
    r = s.put(B + "/api/portfolio/intelligence/config", json={"largest_position_pct": 30}, timeout=30)
    check("config PUT valid", r.status_code == 200, r.status_code)
    got = s.get(B + "/api/portfolio/intelligence/config", timeout=30).json()["thresholds"]
    check("config PUT round-trips", got.get("largest_position_pct") == 30)
    for body, name in (({"largest_position_pct": -1}, "negative"), ({"hhi": 2}, "hhi > 1"),
                       ({"nope": 5}, "unknown key"), ([1, 2], "not an object"),
                       ({"top3_pct": "x"}, "non-numeric")):
        r = s.put(B + "/api/portfolio/intelligence/config", json=body, timeout=30)
        check(f"config PUT invalid → 400 ({name})", r.status_code == 400, r.status_code)

    print(f"\ntimings: cold {cold:.1f}s, warm {warm:.1f}s ({'fixture' if OFFLINE else 'live'}, "
          f"{held} holdings)")
    n = sum(ok for _, ok in RES)
    print(f"{n}/{len(RES)} passed")
    return 0 if n == len(RES) else 1


if __name__ == "__main__":
    raise SystemExit(main())
