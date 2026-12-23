"""v0.8 #/intel structural checks (D4) + screenshots — FIXTURE DATA ONLY.

    LD_LIBRARY_PATH=<chromium libs> .venv/bin/python scripts/smoke/intel_screens.py [OUT_DIR] [--no-shots]

One process: a temp data folder (STOCKLENS_DATA_DIR, set before stocklens is
imported), an audit hook that refuses any access to the project's real
data/charts/reports folders or the real config dir, the §4 fixture ledger
written into the temp folder, the injected FixtureFetch (no network) and
as_of pinned to the fixture date. A uvicorn server on a free 127.0.0.1 port
(never the 8730 service; INTEL_SCREENS_PORT overrides) serves the dashboard.
The run aborts unless THIS process's server reports started (a port held by
another listener, e.g. an ssh forward, must never receive the requests).
Playwright checks each viewport:

  * zero horizontal page overflow (scrollWidth <= viewport width),
  * phones: every intelligence panel in ONE column (same left edge, full
    width), tiles two per row,
  * the limitations banner is present and first-listed item is the
    opening-balance text,
  * no JavaScript errors.

Prints one line per viewport and a summary; exits 1 on any failure.
"""
from __future__ import annotations

import json
import os
import pathlib
import sys
import tempfile
import threading
import time

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

tmp = pathlib.Path(tempfile.mkdtemp(prefix="sl-intel-screens-",
                                    dir=os.environ.get("SMOKE_DIR") or None))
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
    pathlib.Path.home() / ".config" / "stock-analyst"))


def _guard(event, args):
    if event in ("open", "sqlite3.connect", "os.mkdir", "os.remove", "os.rename",
                 "os.replace") and args and isinstance(args[0], (str, bytes, os.PathLike)):
        p = os.path.abspath(os.fsdecode(args[0]))
        if any(p == r or p.startswith(r + os.sep) for r in REAL):
            raise PermissionError(f"intel_screens isolation: {event} {p}")


sys.addaudithook(_guard)

from fixtures import portfolio_v08 as F  # noqa: E402
from stocklens import config  # noqa: E402
from stocklens import portfolio_intel_data as PID  # noqa: E402
from stocklens.portfolio import PortfolioDB  # noqa: E402

assert str(config.data_path("PORTFOLIO_DB")).startswith(str(tmp)), "data folder not isolated"

def _free_port() -> int:
    import socket
    with socket.socket() as s_:
        s_.bind(("127.0.0.1", 0))
        return s_.getsockname()[1]


PORT = int(os.environ.get("INTEL_SCREENS_PORT") or _free_port())
assert PORT != 8730, "never the live dashboard port"
B = f"http://127.0.0.1:{PORT}"
SERVER: dict = {}
OUT = pathlib.Path(next((a for a in sys.argv[1:] if not a.startswith("--")),
                        "docs/reviews/v0.8-screens"))
SHOTS = "--no-shots" not in sys.argv
VIEWPORTS = [(390, 844, "phone"), (412, 915, "phone"), (915, 412, "landscape"),
             (1440, 900, "desktop")]


def serve():
    import uvicorn

    from stocklens.web import auth
    from stocklens.web.app import create_app

    db = F.build(tmp / "build")
    # the server's ledger = the fixture ledger, copied into the temp data folder
    target = config.data_path("PORTFOLIO_DB")
    import sqlite3
    src = sqlite3.connect(db.path)
    dst = sqlite3.connect(target)
    src.backup(dst)
    src.close()
    dst.close()
    PortfolioDB(target)                       # schema check only
    PID.DefaultFetch = F.FixtureFetch         # no network: fixture data only
    PID.today_utc = lambda: F.AS_OF           # as_of pinned to the fixture date
    auth.set_password("intel-screens-pw-123")
    server = uvicorn.Server(uvicorn.Config(create_app(), host="127.0.0.1", port=PORT, log_level="warning"))
    SERVER["s"] = server
    server.run()


def main() -> int:
    t = threading.Thread(target=serve, daemon=True)
    t.start()
    for _ in range(120):                      # our own server must report started
        if SERVER.get("s") is not None and SERVER["s"].started:
            break
        if not t.is_alive():
            break
        time.sleep(0.5)
    if not (t.is_alive() and SERVER.get("s") is not None and SERVER["s"].started):
        print(f"FAIL  server did not start on 127.0.0.1:{PORT} (port in use?) — no requests sent")
        return 1
    from playwright.sync_api import sync_playwright

    if SHOTS:
        OUT.mkdir(parents=True, exist_ok=True)
    failures = 0
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        for w, h, kind in VIEWPORTS:
            ctx = browser.new_context(viewport={"width": w, "height": h}, device_scale_factor=2,
                                      is_mobile=kind == "phone", has_touch=kind != "desktop",
                                      color_scheme="dark")
            page = ctx.new_page()
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            r = ctx.request.post(B + "/api/login", data={"password": "intel-screens-pw-123"})
            assert r.status == 200, r.status
            page.goto(B + "/#/intel?lookback=1y")
            page.wait_for_selector(".intel-panel", timeout=60_000)
            page.wait_for_function("() => !document.querySelector('.spinner')", timeout=60_000)
            page.wait_for_timeout(500)
            m = page.evaluate("""() => {
              const vw = document.documentElement.clientWidth;
              const panels = [...document.querySelectorAll('.intel-panel')].map((p) => {
                const r = p.getBoundingClientRect(); return [Math.round(r.left), Math.round(r.width)]; });
              const grid = document.querySelector('.intel-panel .grid-4');
              const cols = grid ? getComputedStyle(grid).gridTemplateColumns.split(' ').length : 0;
              const banner = document.querySelector('.intel-banner .intel-banner-item');
              const more = !!document.querySelector('#nav-more');
              return { vw, sw: document.documentElement.scrollWidth, panels, cols,
                       banner: banner ? banner.textContent : null, more,
                       panelNames: [...document.querySelectorAll('.intel-panel')].map((p) => p.dataset.panel) };
            }""")
            checks = {
                "no_overflow": m["sw"] <= m["vw"],
                "banner_first_opening_balance": bool(m["banner"]) and
                m["banner"].startswith("Performance starts on the opening-balance date"),
                "seven_panels": len(m["panels"]) == 7,
                "no_js_errors": not errors,
            }
            if kind == "phone":
                lefts = {p[0] for p in m["panels"]}
                checks["single_column"] = len(lefts) == 1
                checks["tiles_two_per_row"] = m["cols"] == 2
            if kind == "landscape":
                checks["landscape_uses_width"] = m["cols"] == 4
            ok = all(checks.values())
            failures += not ok
            shot = ""
            if SHOTS:
                f = OUT / f"intel-{w}x{h}.png"
                page.screenshot(path=str(f), full_page=True)
                shot = f" -> {f}"
                if "--panels" in sys.argv and kind == "phone" and w == 412:
                    for el_ in page.query_selector_all(".intel-panel"):
                        name = el_.get_attribute("data-panel").replace(" ", "-")
                        el_.screenshot(path=str(OUT / f"panel-{name}-{w}.png"))
            print(f"{'PASS' if ok else 'FAIL'}  {w}x{h} {kind:<9} "
                  + " ".join(f"{k}={'ok' if v else 'NO'}" for k, v in checks.items()) + shot)
            if errors:
                print("   js:", errors[0][:200])
            ctx.close()
        browser.close()
    print(json.dumps({"viewports": len(VIEWPORTS), "failed": failures}))
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
