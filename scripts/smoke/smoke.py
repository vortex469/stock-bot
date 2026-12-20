"""v0.5 release smoke against the isolated server on 8731 (throwaway password)."""
import json, os, sys, time
import requests
sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[2]))
from tests.test_schwab_import import FAKE_POSITIONS
B = "http://127.0.0.1:8731"
PW = open(os.path.join(os.environ["SMOKE_DIR"], "pw.txt")).read().strip()
res = []
import requests.sessions
_orig = requests.sessions.Session.request
def _req(self, method, url, **kw):
    for _ in range(6):
        r = _orig(self, method, url, **kw)
        if r.status_code != 429: return r
        time.sleep(31)
    return r
requests.sessions.Session.request = _req
def check(name, ok, detail=""):
    res.append((name, bool(ok))); print(("PASS " if ok else "FAIL ") + name + (f"  [{detail}]" if detail and not ok else ""))

anon = requests.Session()
for path in ["/api/health", "/api/company/AAPL", "/api/compare?symbols=AAPL,SCHD", "/api/portfolio",
             "/api/portfolio/transactions", "/api/portfolio/audit", "/api/portfolio/import/batches",
             "/api/chart/SPY", "/api/company/AAPL/historical"]:
    r = anon.get(B + path); check(f"auth required GET {path}", r.status_code == 401, r.status_code)
for path in ["/api/portfolio/transaction", "/api/portfolio/import/preview", "/api/portfolio/audit/1/undo"]:
    r = anon.post(B + path); check(f"auth required POST {path}", r.status_code == 401, r.status_code)
check("auth required PUT/DELETE tx", anon.put(B + "/api/portfolio/transactions/1", json={}).status_code == 401
      and anon.delete(B + "/api/portfolio/transactions/1").status_code == 401)
check("wrong password rejected", anon.post(B + "/api/login", json={"password": "nope"}).status_code in (401, 403))
for sw in ["/static/manifest.json", "/sw.js", "/static/sw.js"]:
    r = anon.get(B + sw)
    if r.status_code == 200: check(f"PWA asset public {sw}", True); break
s = requests.Session()
r = s.post(B + "/api/login", json={"password": PW}); check("login", r.status_code == 200, r.status_code)
h = s.get(B + "/api/health").json(); check("health version present", h.get("version"), h)
r = s.get(B + "/"); csp = r.headers.get("Content-Security-Policy", "")
check("CSP header on page", "default-src" in csp and "'unsafe-eval'" not in csp, csp[:80])
check("nosniff header", r.headers.get("X-Content-Type-Options") == "nosniff")

t = time.time(); eq = s.get(B + "/api/company/AAPL").json(); te = time.time() - t
check("company AAPL equity package", eq.get("quote_type") == "equity" and eq.get("score", {}).get("total") is not None
      and eq.get("not_applicable") == [], f"{eq.get('quote_type')} {eq.get('not_applicable')}")
et = s.get(B + "/api/company/SCHD").json()
check("company SCHD ETF: company sections not applicable", set(et.get("not_applicable") or []) >=
      {"statements", "health", "dcf", "historical", "sec", "earnings"} and all(v is None for v in (et.get("statements") or {}).values()), et.get("not_applicable"))
check("ETF errors empty", et.get("errors") == [], et.get("errors"))
r = s.get(B + "/api/company/AAPL?sections=valuation,dcf&dcf_growth=0.05&dcf_discount=0.09&dcf_terminal=0.02&dcf_years=5")
d = r.json().get("dcf") or {}
check("DCF params override", r.status_code == 200 and (d.get("assumptions_used") or {}).get("years") == 5, d.get("assumptions_used"))
for q in ["years=0", "years=21", "discount=0.02&terminal=0.03", "growth=abc"]:
    r = s.get(B + "/api/company/AAPL/dcf?" + q); check(f"DCF invalid {q} -> 422", r.status_code == 422, r.status_code)
check("historical years=11 -> 422", s.get(B + "/api/company/AAPL/historical?years=11").status_code == 422)
hv = s.get(B + "/api/company/AAPL/historical?years=2").json()
check("historical AAPL months + coverage", hv.get("months") and hv.get("coverage"), list(hv)[:6])
for bad in ["../etc", "A" * 20, "AA%20PL", "<x>"]:
    r = s.get(B + "/api/company/" + bad); check(f"symbol rejected {bad!r}", r.status_code in (400, 404, 422), r.status_code)
check("compare 1 symbol -> 422", s.get(B + "/api/compare?symbols=AAPL").status_code == 422)
check("compare 5 symbols -> 422", s.get(B + "/api/compare?symbols=AAPL,MSFT,SPY,SCHD,LUNR").status_code == 422)
cmp_ = s.get(B + "/api/compare?symbols=AAPL,SCHD").json()
row = {r["symbol"]: r for r in cmp_.get("rows", [])}
check("compare score == company score (AAPL, SCHD)",
      abs(row["AAPL"]["score_total"] - eq["score"]["total"]) < 1e-9 and abs(row["SCHD"]["score_total"] - et["score"]["total"]) < 1e-9)
c = s.get(B + "/api/chart/SPY?timeframe=1d&period=6mo&panes=volume,rsi").json()
check("chart: 3 panes, short title, legend below", c["layout"]["title"]["text"] == "SPY · 1d"
      and "yaxis3" in c["layout"] and "yaxis4" not in c["layout"] and c["layout"]["legend"]["orientation"] == "h")
# regressions v0.2-v0.4
for path in ["/api/market", "/api/quote/SPY", "/api/ta/SPY", "/api/options/SPY", "/api/fundamentals/AAPL",
             "/api/sec/AAPL", "/api/analyze/SPY", "/api/dividends", "/api/alerts"]:
    r = s.get(B + path); check(f"regression {path} 200", r.status_code == 200, r.status_code)
# portfolio: add / edit / delete / undo, import preview -> confirm -> undo
tx = s.post(B + "/api/portfolio/transaction", json={"symbol": "SPY", "tx_type": "BUY", "quantity": 2, "price": 500, "date": "2026-01-05"}).json()
tid = tx.get("transaction_id"); check("portfolio add", tid, tx)
check("portfolio edit", s.put(B + f"/api/portfolio/transactions/{tid}", json={"quantity": 3}).status_code == 200)
check("oversell SELL refused", s.post(B + "/api/portfolio/transaction", json={"symbol": "SPY", "tx_type": "SELL", "quantity": 99, "price": 1, "date": "2026-02-01"}).status_code == 400)
check("portfolio delete", s.delete(B + f"/api/portfolio/transactions/{tid}").status_code == 200)
aud = s.get(B + "/api/portfolio/audit").json(); last = (aud.get("audit") or aud.get("rows") or [{}])[0]
check("audit records delete", last.get("action") == "DELETE", last.get("action"))
u = s.post(B + f"/api/portfolio/audit/{last.get('audit_id')}/undo")   # rows are keyed audit_id, not id
check("undo delete", u.status_code == 200 and (u.json().get("transaction") or {}).get("id") == tid, u.text[:120])
files = {"file": ("fake.csv", FAKE_POSITIONS, "text/csv")}
check("import confirm without preview refused", s.post(B + "/api/portfolio/import", files=files, data={"opening_date": "2026-01-02"}).status_code in (400, 409))
pv = s.post(B + "/api/portfolio/import/preview", files=files, data={"opening_date": "2026-01-02"}).json()
check("import preview: no account in output", "999" not in json.dumps(pv) and "Fake Account" not in json.dumps(pv))
cf = s.post(B + "/api/portfolio/import", files=files, data={"opening_date": "2026-01-02", "digest": pv.get("digest", "")})
check("import confirm with digest", cf.status_code == 200, cf.text[:120])
bid = (cf.json().get("batch_id") or "")
check("import undo batch", s.post(B + f"/api/portfolio/import/batches/{bid}/undo").status_code == 200)
pf = s.get(B + "/api/portfolio").json(); check("portfolio summary", "positions" in pf or "summary" in pf, list(pf)[:5])
print(f"\n{sum(ok for _, ok in res)}/{len(res)} passed; company AAPL cold {te:.1f}s")
