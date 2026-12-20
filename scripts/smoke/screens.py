"""Release screenshots against the isolated smoke server (scripts/smoke/launch.py).

    SMOKE_DIR=... .venv/bin/python scripts/smoke/screens.py OUT_DIR

Viewports: 390x844 (phone), 412x915 (Galaxy-class phone), 915x412 (landscape).
Views: company AAPL / LUNR / SCHD, compare, portfolio, chart.
Seeds a few demo transactions into the THROWAWAY smoke database only, so the
portfolio view has rows; it never talks to the real server.
"""
import os
import pathlib
import sys

import requests
from playwright.sync_api import sync_playwright

B = "http://127.0.0.1:8731"
OUT = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else "docs/reviews/v0.5-screens")
OUT.mkdir(parents=True, exist_ok=True)
PW = (pathlib.Path(os.environ["SMOKE_DIR"]) / "pw.txt").read_text().strip()

VIEWPORTS = [(390, 844), (412, 915), (915, 412)]
VIEWS = [
    ("company-AAPL", "#/company/AAPL", ".co-score, .company, main"),
    ("company-LUNR", "#/company/LUNR", ".co-score, .company, main"),
    ("company-SCHD", "#/company/SCHD", ".co-score, .company, main"),
    ("compare", "#/compare?symbols=AAPL,SCHD,LUNR", "main"),
    ("portfolio", "#/portfolio", "main"),
    ("chart", "#/chart/SPY", ".js-plotly-plot, main"),
]

# demo rows, throwaway DB only
s = requests.Session()
assert s.post(B + "/api/login", json={"password": PW}).status_code == 200
rows = s.get(B + "/api/portfolio/transactions").json().get("transactions", [])
if not any(r.get("note") == "smoke demo" for r in rows):
    for sym, q, p, d in [("AAPL", 10, 190, "2025-06-02"), ("SCHD", 40, 27, "2025-07-01"),
                         ("LUNR", 50, 9.5, "2025-09-15")]:
        s.post(B + "/api/portfolio/transaction",
               json={"symbol": sym, "tx_type": "BUY", "quantity": q, "price": p, "date": d,
                     "note": "smoke demo"})

with sync_playwright() as pw:
    browser = pw.chromium.launch()
    for w, h in VIEWPORTS:
        ctx = browser.new_context(viewport={"width": w, "height": h}, device_scale_factor=2,
                                  is_mobile=w < h, has_touch=True, color_scheme="dark")
        page = ctx.new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        r = ctx.request.post(B + "/api/login", data={"password": PW})
        assert r.status == 200, r.status
        page.goto(B + "/#/market")
        for name, route, sel in VIEWS:
            page.goto(B + "/" + route)
            try:
                page.wait_for_selector(sel, timeout=60_000)
                # packages take seconds: wait until no spinner is left
                page.wait_for_function("() => !document.querySelector('.spinner')", timeout=180_000)
                page.wait_for_load_state("networkidle", timeout=90_000)
            except Exception as exc:  # noqa: BLE001 — still capture what rendered
                print(f"WARN {name} {w}x{h}: {type(exc).__name__}")
            page.wait_for_timeout(1500)
            # horizontal overflow: elements wider than the viewport
            over = page.evaluate("""() => {
              const vw = document.documentElement.clientWidth, out = [];
              for (const e of document.querySelectorAll('body *')) {
                const r = e.getBoundingClientRect();
                if (r.width && r.right > vw + 1 && getComputedStyle(e).position !== 'fixed') {
                  let p = e.parentElement, clipped = false;
                  while (p) { const ox = getComputedStyle(p).overflowX;
                    if (ox === 'auto' || ox === 'scroll' || ox === 'hidden') { clipped = true; break; }
                    p = p.parentElement; }
                  if (!clipped) out.push((e.className || e.tagName) + ' ' + Math.round(r.right));
                }
              }
              return [document.documentElement.scrollWidth, vw, out.slice(0, 6)];
            }""")
            f = OUT / f"{name}-{w}x{h}.png"
            page.screenshot(path=str(f), full_page=True)
            flag = f"  OVERFLOW scrollWidth={over[0]} vw={over[1]} {over[2]}" if over[0] > over[1] else ""
            print(f"{f}  js-errors={len(errors)}" + (f" {errors[-1][:100]}" if errors else "") + flag)
        ctx.close()
    browser.close()
