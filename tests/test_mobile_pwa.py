"""Phone support (Galaxy Note 412×915 / 915×412, 390×844) and the PWA shell.

Static checks of the markup/CSS that the layout depends on, plus the
service worker's behaviour run in the JS runtime (STOCKLENS_NODE)."""
import json
import os
import re
import shutil
import struct
import subprocess
from pathlib import Path

import pytest

STATIC = Path(__file__).resolve().parent.parent / "web" / "static"


def _css():
    return (STATIC / "style.css").read_text()


def _node():
    return os.environ.get("STOCKLENS_NODE") or shutil.which("node")


def test_viewport_color_scheme_and_manifest_link():
    html = (STATIC / "index.html").read_text()
    assert 'content="width=device-width, initial-scale=1, viewport-fit=cover"' in html
    assert '<meta name="color-scheme" content="dark">' in html
    assert '<meta name="theme-color" content="#0b0e14">' in html
    assert '<link rel="manifest" href="/manifest.json">' in html
    root = _css()[_css().index(":root {"):]
    assert "color-scheme: dark;" in root[:root.index("\n}")]


def test_safe_area_insets_applied():
    css = _css()
    for side in ("top", "right", "bottom", "left"):
        assert f"--sa-{side}: env(safe-area-inset-{side}, 0px);" in css

    def block(sel):
        b = css[css.index(sel + " {"):]
        return b[:b.index("\n}")]
    assert "var(--sa-top)" in block("#topbar") and "var(--sa-left)" in block("#topbar")
    assert "var(--sa-bottom)" in block("#nav-mobile")
    assert "var(--sa-bottom)" in block("#main-col")
    assert "var(--sa-left)" in block("#view") and "var(--sa-right)" in block("#view")


def test_touch_targets_and_input_font_on_coarse_pointers():
    css = _css()
    b = css[css.index("@media (pointer: coarse) {"):]
    b = b[:b.index("\n}\n")]
    assert "min-height: 44px" in b and ".btn-sm" in b and ".nav-item" in b
    assert re.search(r"input, select, textarea, \.input, \.input-sm[^{]*\{\s*font-size: 16px", b)


def test_landscape_phone_keeps_mobile_layout_and_full_width_tables():
    css = _css()
    # every desktop switch also needs height, so 915×412 stays mobile
    assert "@media (min-width: 900px) {" not in css
    assert css.count("@media (min-width: 900px) and (min-height: 501px) {") == 2
    land = css[css.index("@media (orientation: landscape) and (max-height: 500px) {"):]
    land = land[:land.index("\n}\n")]
    assert ".table-wrap { max-height: none; }" in land


def _png_size(p: Path):
    data = p.read_bytes()
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    return struct.unpack(">II", data[16:24])


def test_manifest_installable_fields_and_icons():
    m = json.loads((STATIC / "manifest.json").read_text())
    assert m["name"] == "StockLens" and m["display"] == "standalone"
    assert m["start_url"] == "/" and m["theme_color"] == m["background_color"] == "#0b0e14"
    sizes = {i["sizes"] for i in m["icons"]}
    assert {"192x192", "512x512"} <= sizes
    for i in m["icons"]:
        path = STATIC / i["src"].replace("/static/", "", 1)
        w, h = _png_size(path)
        assert f"{w}x{h}" == i["sizes"]


@pytest.fixture()
def client():
    from fastapi.testclient import TestClient

    from stocklens.web import app as webapp
    return TestClient(webapp.create_app())     # conftest: tmp data/config


def test_pwa_assets_served_without_login(client):
    for path, ctype in (("/manifest.json", "application/json"), ("/sw.js", "javascript"),
                        ("/static/icons/icon-192.png", "image/png"),
                        ("/static/icons/icon-512.png", "image/png")):
        r = client.get(path)
        assert r.status_code == 200, path
        assert ctype in r.headers["content-type"], path


def test_service_worker_registered_only_in_secure_context():
    js = (STATIC / "app.js").read_text()
    f = js[js.index("function registerShellWorker()"):]
    f = f[:f.index("\n}\n")]
    assert "window.isSecureContext" in f and "register('/sw.js')" in f


@pytest.mark.skipif(not _node(), reason="no JS runtime (set STOCKLENS_NODE or put node on PATH)")
def test_service_worker_never_touches_api_and_is_network_first(tmp_path):
    sw = (STATIC / "sw.js").read_text()
    harness = r"""
const handlers = {}; const log = [];
var self = { location: { origin: 'https://h' }, addEventListener: (t, f) => { handlers[t] = f; },
             skipWaiting: () => Promise.resolve(), clients: { claim: () => Promise.resolve() } };
const store = {};
var caches = {
  open: () => Promise.resolve({ addAll: () => Promise.resolve(), put: (k, v) => { store[typeof k === 'string' ? k : k.url] = v; return Promise.resolve(); } }),
  match: (k) => Promise.resolve(store[typeof k === 'string' ? k : k.url] || 'MISS'),
  keys: () => Promise.resolve([]), delete: () => Promise.resolve(true) };
let online = true;
var fetch = (req) => online ? Promise.resolve({ ok: true, type: 'basic', body: 'net:' + req.url, clone() { return { body: 'cached:' + req.url }; } })
                            : Promise.reject(new Error('offline'));
class URLx { constructor(u) { const m = u.match(/^(https?:\/\/[^/]+)(\/[^?]*)/); this.origin = m[1]; this.pathname = m[2]; } }
var URL = URLx;
""" + sw + r"""
function ev(url, mode, method) {
  const e = { request: { url, mode: mode || 'cors', method: method || 'GET' }, responded: null,
              respondWith(p) { this.responded = p; } };
  handlers.fetch(e); return e;
}
(async () => {
  const out = {};
  out.api = ev('https://h/api/quote/AAPL').responded === null;
  out.post = ev('https://h/static/app.js', 'cors', 'POST').responded === null;
  out.other = ev('https://cdn.example/x.js').responded === null;
  const r1 = await ev('https://h/static/app.js').responded;
  out.net_first = r1.body;
  await Promise.resolve(); await Promise.resolve();
  online = false;
  const r2 = await ev('https://h/static/app.js').responded;
  out.offline_fallback = r2.body;
  const nav = await ev('https://h/', 'navigate').responded;
  out.nav_offline = nav === 'MISS' ? 'MISS' : nav.body;
  console.log(JSON.stringify(out));
})();
"""
    script = tmp_path / "sw_test.js"
    script.write_text(harness)
    res = subprocess.run([_node(), str(script)], capture_output=True, text=True, check=True)
    assert res.stdout.strip(), res.stderr
    out = json.loads(res.stdout.strip().splitlines()[-1])
    assert out["api"] and out["post"] and out["other"]          # not intercepted
    assert out["net_first"] == "net:https://h/static/app.js"    # network used when up
    assert out["offline_fallback"] == "cached:https://h/static/app.js"
