"""Dashboard: Schwab texts for every state, wiring, service worker
(docs/v087-contract.md §6). The browser part is scripts-free: the text rules
run in node; layout at 412 px is checked in Chromium when Playwright is there."""
import json
import re
import subprocess
from pathlib import Path

import pytest

import jsruntime
from stocklens import schwab

STATIC = Path(__file__).resolve().parent.parent / "web" / "static"
APP = (STATIC / "app.js").read_text()
WARN_STATES = {"scope_blocked", "expired", "expiring"}


def _node(expr):
    js = APP[APP.index("/* SCHWAB TEXT START"):APP.index("/* SCHWAB TEXT END")]
    r = subprocess.run([jsruntime.node(), "-e", f"{js}\nconsole.log(JSON.stringify({expr}))"],
                       capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def _s(state, **kw):
    return {"state": state, "reason": None, "days_left": None, "hours_left": None, "paused_until_utc": None, **kw}


@pytest.mark.needs_node
def test_every_state_has_a_line_and_the_right_ones_warn_everywhere():
    states = {"not_configured": {}, "config_error": {"reason": "missing in schwab.env: X"}, "scope_blocked": {"reason": "api trading"},
              "login_needed": {}, "expired": {"days_left": 0, "hours_left": 0}, "expiring": {"days_left": 1, "hours_left": 30},
              "unavailable": {"days_left": 5, "hours_left": 121}, "connected": {"days_left": 5, "hours_left": 121}}
    got = _node(json.dumps([_s(k, **v) for k, v in states.items()]) + ".map(schwabText)")
    texts = dict(zip(states, got))
    assert {k for k, t in texts.items() if t.get("warning")} == WARN_STATES
    assert texts["connected"]["line"] == "connected · 5 days left"
    assert texts["not_configured"]["line"] == "not set up"
    assert "stocklens schwab login" in texts["expired"]["warning"] and "stocklens schwab login" in texts["expiring"]["warning"]
    assert "1 day left" in texts["expiring"]["warning"] and "api trading" in texts["scope_blocked"]["warning"]
    assert "missing in schwab.env: X" in texts["config_error"]["line"]


@pytest.mark.needs_node
def test_time_left_and_pause():
    f = lambda **k: _node(f"schwabText({json.dumps(_s('expiring', **k))})")  # noqa: E731
    assert "5 hours left" in f(days_left=0, hours_left=5)["warning"]
    assert "1 hour left" in f(days_left=0, hours_left=1)["warning"]
    assert "less than 1 hour left" in f(days_left=0, hours_left=0)["warning"]
    assert "paused" in f(days_left=1, hours_left=30, paused_until_utc="2026-12-23T00:00:00+00:00")["warning"]


@pytest.mark.needs_node
def test_price_time_and_fallback_texts():
    fmt = "(x) => 'T' + x"
    assert _node(f"priceWhen({{quote_time_utc: '1', fetched_at_utc: '2', delay: 'realtime'}}, {fmt})") == "price T1 · real-time"
    assert _node(f"priceWhen({{fetched_at_utc: '2', delay: 'delayed'}}, {fmt})") == "fetched T2 · delayed"
    assert _node("fallbackText({fallback: {from: 'schwab', reason: 'expired'}})") == "Schwab: login expired"
    assert _node("fallbackText({})") == ""
    known = set(_node("Object.keys(FALLBACK_REASONS)"))
    assert known == set(schwab.MESSAGES) - {"not_configured", "forbidden", "login_failed"}


def test_page_asks_for_the_status_and_never_for_the_address():
    assert "setInterval(checkSchwab, 300000)" in APP
    assert "addEventListener('hashchange', checkSchwab)" in APP
    assert not re.search(r"redirect.?url|schwab/login", APP, re.I)


def test_service_worker_never_stores_the_status():
    sw = (STATIC / "sw.js").read_text()
    assert re.search(r"/api/", sw) and "schwab" not in sw


@pytest.fixture
def site(tmp_path, monkeypatch):
    """A real server with fake market data and a fake Schwab, in a thread."""
    import socket
    import threading
    import time

    import uvicorn

    import fakes_schwab as F
    import v086_routes as V
    from stocklens import monitor
    from stocklens.portfolio import PortfolioDB
    from stocklens.web import app, auth

    V.patch(monkeypatch.setattr)
    fake = F.FakeSchwab()
    monkeypatch.setattr(schwab, "transport", fake)
    F.write_env()
    F.write_token(age=5.5 * 86400)
    monitor.save_config(monitor.MonitorConfig(symbols=["AAPL", "BRK-B", "SCHD"]))
    PortfolioDB().add_transaction("AAPL", "BUY", quantity=10, price=150, date="2026-01-05")
    auth.set_password("testpass123")
    application = app.create_app()
    application.state.provider_guard.allow = lambda *_: True
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(application, host="127.0.0.1", port=port, log_level="error"))
    t = threading.Thread(target=server.run, daemon=True)
    t.start()
    while not server.started:
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}", fake
    server.should_exit = True
    t.join(10)


@pytest.mark.parametrize("width", [412, 1280])
def test_pages_in_a_browser(site, width):
    from playwright.sync_api import sync_playwright

    import fakes_schwab as F
    url, fake = site
    with sync_playwright() as p:
        b = p.chromium.launch()
        page = b.new_page(viewport={"width": width, "height": 900})

        def until(test, what):              # polled from here: the page's CSP forbids string predicates
            for _ in range(100):
                if test():
                    return
                page.wait_for_timeout(100)
            raise AssertionError(what)
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(url)
        page.fill("#login-password", "testpass123")
        page.click("#login-btn")
        page.wait_for_selector(".watch-card")
        page.wait_for_selector("#schwab-warning")
        until(lambda: "left" in page.inner_text("#schwab-line"), "status line")
        assert page.inner_text("#schwab-line") == "Schwab: login expires soon · 1 day left"
        cards = page.inner_text(".watch-grid")
        assert "src: schwab" in cards and "real-time" in cards and "Schwab: symbol unknown" in cards

        def fits():
            assert page.evaluate("document.documentElement.scrollWidth") <= width, page.url
        fits()
        for route, words in (("#/chart/AAPL", None), ("#/portfolio", "schwab · price"), ("#/options/AAPL", "schwab"),
                             ("#/dividends", None), ("#/alerts", None)):
            page.evaluate("h => { location.hash = h }", route)
            page.wait_for_timeout(300)
            until(lambda: page.locator("#view .spinner").count() == 0, route)
            assert page.is_visible("#schwab-warning"), route        # on every page
            if words:
                assert words in page.inner_text("#view"), route
            fits()
        page.evaluate("location.hash = '#/chart/AAPL'")
        page.wait_for_selector(".chart-plot")
        page.locator("select").first.select_option("5m")
        until(lambda: "regular hours" in page.inner_text("#chart-container"), "intraday chart")
        text = page.inner_text("#chart-container")
        assert "source: schwab" in text and "adjusted for splits" in text
        fits()
        page.click("#schwab-warning button")
        page.wait_for_selector("#schwab-warning", state="detached")
        F.write_token(age=8 * 86400)                              # another state warns again, without a restart
        page.evaluate("location.hash = '#/market'")
        page.wait_for_selector("#schwab-warning.error-banner")
        page.wait_for_selector(".watch-card")
        assert "Schwab: login expired" in page.inner_text(".watch-grid")
        fits()
        b.close()
    assert errors == []
