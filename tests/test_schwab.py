"""Schwab client: allowed requests, secrets, login, tokens, limits, status
(docs/v087-contract.md §2-§4, §6.1, §7.2). Fake replies only."""
import ast
import json
import logging
import re
import stat
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
import requests

import fakes_schwab as F
from stocklens import schwab, schwab_cli, schwab_data

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def fake(monkeypatch):
    f = F.FakeSchwab()
    monkeypatch.setattr(schwab, "transport", f)
    F.write_env()
    F.write_token()
    return f


def state():
    return json.loads((schwab.folder() / schwab.STATE_FILE).read_text())


def mode(name):
    return stat.S_IMODE((schwab.folder() / name).stat().st_mode)


# -- H1: market data only ------------------------------------------------------ #
def test_h1_the_complete_list_of_requests():
    assert schwab.ENDPOINTS == {
        "token": ("POST", "/v1/oauth/token"), "quotes": ("GET", "/marketdata/v1/quotes"),
        "pricehistory": ("GET", "/marketdata/v1/pricehistory"),
        "expirationchain": ("GET", "/marketdata/v1/expirationchain"), "chains": ("GET", "/marketdata/v1/chains")}


@pytest.mark.parametrize("name", ["accounts", "orders", "/trader/v1/accounts", "../../trader/v1/accounts",
                                  "https://api.schwabapi.com/trader/v1/accounts", "", None, "token", ("quotes",)])
def test_h1_other_requests_are_refused_before_anything_is_sent(fake, name):
    with pytest.raises(schwab.SchwabError) as e:
        schwab.get(name, {})
    assert e.value.code == "forbidden"
    if name != "token":
        with pytest.raises(schwab.SchwabError):
            schwab._send(name, {})
    assert fake.calls == []


def test_h1_no_trading_address_or_schwab_library_in_the_code():
    files = [*ROOT.glob("stocklens/**/*.py"), *ROOT.glob("scripts/**/*.py"), *ROOT.glob("web/static/*.js")]
    hosts, senders = [], []
    for p in files:
        text = p.read_text()
        assert not re.search(r"/trader/|/accounts\b|accountNumbers|userPreference|/orders\b|placeOrder|place_order|schwabdev|schwab[-_]py", text), p
        if "schwabapi" in text:
            hosts.append(p.name)
        if p.suffix == ".py":
            for node in ast.walk(ast.parse(text)):
                if isinstance(node, (ast.Import, ast.ImportFrom)):
                    names = [getattr(node, "module", "") or "", *(a.name for a in node.names)]
                    if isinstance(node, ast.Import) or node.level == 0:      # schwab-py is imported as "schwab"
                        assert not {"schwabdev", "schwab"} & {n.split(".")[0] for n in names[:1] + names[1:] * isinstance(node, ast.Import)}, p
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "transport":
                    senders.append(p.name)
    assert hosts == ["schwab.py"]              # one file knows the address ...
    assert senders == ["schwab.py"]            # ... and one call sends


def test_h1_no_schwab_library_is_installed():
    import importlib.metadata
    names = {(d.metadata["Name"] or "").lower().replace("_", "-") for d in importlib.metadata.distributions()}
    assert not {n for n in names if "schwab" in n}


def test_h1_symbols_travel_only_as_query_values(fake):
    schwab_data.quotes(["AAPL", "BRK.B"])
    name, params, data, headers = fake.calls[0]
    assert (name, params["symbols"], data) == ("quotes", "AAPL,BRK/B", {})


def test_transport_refuses_redirects_proxies_and_huge_replies(monkeypatch):
    seen = {}

    class R:
        status_code, headers = 302, {"Location": "https://elsewhere.example"}
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def iter_content(self, n): return iter(self.body)
    R.body = [b"x"]

    def request(self, method, url, **kw):
        seen.update(kw, trust_env=self.trust_env)
        return R()
    monkeypatch.setattr(requests.Session, "request", request)
    status, _h, _b = schwab._requests_transport("GET", schwab.HOST, {}, {}, None)
    assert status == 302 and seen["allow_redirects"] is False and seen["verify"] is True
    assert seen["trust_env"] is False and seen["timeout"] == (5, 10)
    R.body = [b"x" * 1024 * 1024] * 11
    with pytest.raises(schwab.SchwabError) as e:
        schwab._requests_transport("GET", schwab.HOST, {}, {}, None)
    assert e.value.code == "bad_reply"


def test_a_redirect_is_a_failure(fake):
    fake.script["quotes"] = (302, {"location": "https://elsewhere.example"}, b"")
    assert schwab_data.quotes(["AAPL"]) == ({}, {"AAPL": "bad_reply"})


# -- settings and files -------------------------------------------------------- #
def test_not_set_up_writes_nothing_and_asks_nothing(monkeypatch):
    f = F.FakeSchwab()
    monkeypatch.setattr(schwab, "transport", f)
    before = sorted(p.name for p in schwab.folder().iterdir())
    assert schwab.status()["state"] == "not_configured"
    assert schwab_data.quotes(["AAPL"]) == ({}, {})
    assert schwab.logout() is False
    assert f.calls == [] and sorted(p.name for p in schwab.folder().iterdir()) == before


@pytest.mark.parametrize("text, words", [
    (f"SCHWAB_APP_KEY={F.KEY}\n", "SCHWAB_APP_SECRET, SCHWAB_CALLBACK_URL"),
    (f"SCHWAB_APP_KEY={F.KEY}\nSCHWAB_APP_SECRET={F.SECRET}\nSCHWAB_CALLBACK_URL=https://example.com/x\n", "127.0.0.1"),
    (f"SCHWAB_APP_KEY={F.KEY}\nSCHWAB_APP_SECRET={F.SECRET}\nSCHWAB_CALLBACK_URL=http://127.0.0.1\n", "127.0.0.1"),
    (f"SCHWAB_APP_KEY={F.KEY}\nSCHWAB_APP_SECRET={F.SECRET}\nSCHWAB_CALLBACK_URL=https://127.0.0.1.evil.com\n", "127.0"),
    (f"SCHWAB_APP_KEY={F.KEY}\nSCHWAB_APP_SECRET={F.SECRET}\nSCHWAB_CALLBACK_URL=https://127.0.0.1@evil.com\n", "127.0"),
])
def test_bad_settings_are_named_without_their_content(fake, text, words):
    F.write_env(text=text)
    s = schwab.status()
    assert s["state"] == "config_error" and words in s["reason"]
    assert not any(m in json.dumps(s) for m in F.MARKERS) and "evil" not in json.dumps(s)


@pytest.mark.parametrize("bits", [0o640, 0o604, 0o644])
def test_files_others_can_read_are_refused(fake, bits):
    (schwab.folder() / schwab.TOKEN_FILE).chmod(bits)
    assert schwab.status()["state"] == "login_needed" and "chmod 600" in schwab.status()["reason"]
    (schwab.folder() / schwab.TOKEN_FILE).chmod(0o600)
    (schwab.folder() / schwab.ENV_FILE).chmod(bits)
    assert schwab.status()["state"] == "config_error"
    assert schwab_data.quotes(["AAPL"]) == ({}, {"AAPL": "config_error"}) and fake.calls == []


@pytest.mark.parametrize("text", ["", "{", "[]", '{"access_token": "x"}', "\x00"])
def test_a_damaged_token_file_means_login_needed(fake, text):
    (schwab.folder() / schwab.TOKEN_FILE).write_text(text)
    assert schwab.status()["state"] == "login_needed" and "damaged" in schwab.status()["reason"]


def test_a_damaged_state_file_uses_the_fallback(fake):
    (schwab.folder() / schwab.STATE_FILE).write_text("{")
    (schwab.folder() / schwab.STATE_FILE).chmod(0o600)
    assert schwab_data.quotes(["AAPL"]) == ({}, {"AAPL": "state_error"}) and fake.calls == []
    assert schwab.status()["state"] == "unavailable"


# -- login ---------------------------------------------------------------------- #
def login(pasted=None, state_="S1"):
    creds = schwab.credentials()
    return schwab.finish_login(creds, state_, pasted or
                               f"{F.CALLBACK}/?code={F.CODE.replace('@', '%40')}&session=x&state=S1")


def test_login_stores_a_private_token_and_resets_the_state(fake):
    schwab._update_state(lambda s: s.update(scope_blocked="x", rejected_login="login1", paused_until=time.time() + 99))
    expires = login()
    assert expires == pytest.approx(time.time() + 7 * 86400, abs=5)
    sent = fake.calls[0][2]
    assert sent == {"grant_type": "authorization_code", "code": F.CODE, "redirect_uri": F.CALLBACK}
    assert mode(schwab.TOKEN_FILE) == mode(schwab.STATE_FILE) == mode(schwab.TOKEN_LOCK) == 0o600
    stored = (schwab.folder() / schwab.TOKEN_FILE).read_text()
    assert "MARKERIDTOKEN" not in stored and schwab.status()["state"] == "connected"


@pytest.mark.parametrize("pasted", [
    "https://127.0.0.1:9999/?code=C&state=S1", "https://evil.example/?code=C&state=S1",
    f"{F.CALLBACK}/?code=C&state=OTHER", f"{F.CALLBACK}/?code=C", f"{F.CALLBACK}/?state=S1",
    f"{F.CALLBACK}/?code=&state=S1", f"{F.CALLBACK}/?error=denied&state=S1", "nonsense", "https://[", f"{F.CALLBACK}/?code=C&state=\xe9",
])
def test_a_wrong_address_is_refused_and_keeps_the_old_login(fake, pasted):
    before = (schwab.folder() / schwab.TOKEN_FILE).read_text()
    with pytest.raises(schwab.SchwabError) as e:
        login(pasted)
    assert e.value.code == "login_failed" and pasted not in str(e.value)
    assert fake.calls == [] and (schwab.folder() / schwab.TOKEN_FILE).read_text() == before


def test_a_rejected_code_keeps_the_old_login(fake):
    fake.script["token"] = 400
    before = (schwab.folder() / schwab.TOKEN_FILE).read_text()
    with pytest.raises(schwab.SchwabError) as e:
        login()
    assert e.value.code == "login_failed" and "text from Schwab" not in str(e.value)
    assert (schwab.folder() / schwab.TOKEN_FILE).read_text() == before


@pytest.mark.parametrize("command", ["login", "logout", "check"])
def test_owner_commands_need_a_terminal(fake, command, capsys):
    assert schwab_cli.run(command) == 2
    assert "interactive terminal" in capsys.readouterr().err and fake.calls == []


def test_login_command_prints_nothing_secret(fake, monkeypatch, capsys):
    monkeypatch.setattr(schwab_cli, "_interactive", lambda: True)
    monkeypatch.setattr(schwab_cli.secrets, "token_urlsafe", lambda n: "S1")
    prompts = []

    def hidden(prompt):
        prompts.append(prompt)
        return f"{F.CALLBACK}/?code={F.CODE}&state=S1"
    monkeypatch.setattr(schwab_cli.getpass, "getpass", hidden)
    assert schwab_cli.run("login") == 0 and prompts
    out = "".join(capsys.readouterr())
    assert out.count(F.KEY) == 1 and "Connected. Login expires on" in out
    assert not any(m in out for m in F.MARKERS if m != F.KEY)
    fake.script["token"] = 400
    assert schwab_cli.run("login") == 1
    assert not any(m in capsys.readouterr().err for m in F.MARKERS)


# -- scope ------------------------------------------------------------------------ #
@pytest.mark.parametrize("scope", ["api", "API", "", None, []])
def test_expected_scopes_are_accepted(fake, scope):
    fake.token["scope"] = scope
    login()
    assert schwab.status()["state"] == "connected"


def test_a_missing_scope_is_accepted(fake):
    del fake.token["scope"]
    login()
    assert schwab.status()["state"] == "connected"


@pytest.mark.parametrize("scope", ["api trading", "accounts", ["api", "orders"], "readonly"])
def test_a_wider_scope_at_login_stops_every_token(fake, scope):
    fake.token["scope"] = scope
    before = (schwab.folder() / schwab.TOKEN_FILE).read_text()
    with pytest.raises(schwab.SchwabError) as e:
        login()
    assert e.value.code == "scope_blocked"
    assert (schwab.folder() / schwab.TOKEN_FILE).read_text() == before      # new token not saved
    fake.calls.clear()
    assert schwab_data.quotes(["AAPL"]) == ({}, {"AAPL": "scope_blocked"})  # old one not used
    assert fake.calls == [] and schwab.status()["state"] == "scope_blocked"
    fake.token["scope"] = "api"
    login()
    assert schwab.status()["state"] == "connected"


def test_a_wider_scope_at_renewal_stops_the_renewal(fake):
    F.write_token(access_left=10)
    fake.token["scope"] = "api trading"
    assert schwab_data.quotes(["AAPL"]) == ({}, {"AAPL": "scope_blocked"})
    assert fake.count("quotes") == 0 and schwab.status()["reason"] == "api trading"


# -- tokens ------------------------------------------------------------------------ #
def test_renewal_two_minutes_before_expiry_keeps_the_login_time(fake):
    F.write_token(age=5000, access_left=100)
    before = schwab._token()
    assert "AAPL" in schwab_data.quotes(["AAPL"])[0]
    after = schwab._token()
    assert after["login_at"] == before["login_at"] and after["access_token"] == "MARKERNEW00006"
    assert after["login_id"] == before["login_id"] and mode(schwab.TOKEN_FILE) == 0o600
    assert fake.calls[1][3]["Authorization"] == "Bearer MARKERNEW00006"


def test_401_renews_once_then_gives_up(fake):
    seen = iter([401, None])
    fake.script["quotes"] = lambda p, d: next(seen) or F.quote_reply(["AAPL"])
    assert "AAPL" in schwab_data.quotes(["AAPL"])[0] and fake.count("token") == 1
    schwab_data.clear_cache()
    fake.script["quotes"] = 401
    fake.calls.clear()
    assert schwab_data.quotes(["AAPL"])[1] == {"AAPL": "unauthorized"}
    assert fake.count("quotes") == 2 and fake.count("token") == 1


def test_early_rejection_is_expired_everywhere(fake):
    F.write_token(access_left=0)
    fake.script["token"] = 400
    assert schwab_data.quotes(["AAPL"])[1] == {"AAPL": "expired"}
    assert schwab.status()["state"] == "expired" and state()["rejected_login"] == "login1"
    fake.calls.clear()
    schwab_data.quotes(["AAPL"])
    assert fake.calls == []                                     # not asked again


@pytest.mark.parametrize("status, code", [(429, "rate_limited"), (500, "server_error"), (503, "server_error"),
                                          (403, "refused")])
def test_a_token_server_error_does_not_end_the_login(fake, status, code):
    F.write_token(access_left=0)
    fake.script["token"] = status
    assert schwab_data.quotes(["AAPL"])[1] == {"AAPL": code}
    assert schwab.status()["state"] == "unavailable"


def test_a_refused_renewal_is_asked_once_per_page(fake):
    F.write_token(access_left=0)
    fake.script["token"] = 403
    names = [a + b for a in "ABCDEFGH" for b in "KLMNOPQRST"]
    assert set(schwab_data.quotes(names)[1].values()) == {"refused"} and fake.count("token") == 1


def test_a_refused_batch_does_not_stop_the_others(fake):
    fake.script["quotes"] = 400
    schwab_data.quotes([a + b for a in "ABCDEFGH" for b in "KLMNOPQRST"])
    assert fake.count("quotes") == 4


def test_a_token_429_honours_the_stated_time(fake):
    F.write_token(access_left=0)
    fake.script["token"] = (429, {"retry-after": "300"}, b"")
    schwab_data.quotes(["AAPL"])
    assert state()["paused_until"] == pytest.approx(time.time() + 300, abs=5)
    schwab_data.quotes(["AAPL"])
    assert fake.count("token") == 1


def test_only_the_contracts_reasons_pause(fake):
    """§4.1, §4.3: a 429, or three outage failures in a row. A 401 on one endpoint does not stop the others."""
    fake.script["chains"] = 401
    for _ in range(4):
        with pytest.raises(schwab.SchwabError) as e:
            schwab_data.chain("AAPL", fake.expiries[0])
        assert e.value.code == "unauthorized"
    assert "AAPL" in schwab_data.quotes(["AAPL"])[0]
    schwab_data.clear_cache()
    answers = iter([500, 404, 500, 404, 500, 500, 500])
    fake.script["quotes"] = lambda p, d: next(answers)
    codes = [schwab_data.quotes(["AAPL"])[1]["AAPL"] for _ in range(8)]
    assert codes[-1] == "paused" and "paused" not in codes[:-1]


@pytest.mark.parametrize("text, bits", [("{", 0o600), ("[]", 0o600), ("{}", 0o644)])
def test_a_login_repairs_a_damaged_state_file(fake, text, bits):
    p = schwab.folder() / schwab.STATE_FILE
    p.write_text(text)
    p.chmod(bits)
    login()
    assert schwab.status()["state"] == "connected" and mode(schwab.STATE_FILE) == 0o600
    assert not (schwab.folder() / schwab.PROBE_FILE).exists()


def test_a_failed_login_keeps_a_scope_block(fake):
    schwab._update_state(lambda s: s.update(scope_blocked="wide"))
    fake.script["token"] = 400
    with pytest.raises(schwab.SchwabError):
        login()
    assert schwab.status()["state"] == "scope_blocked"


def test_a_token_file_that_cannot_be_written_is_found_before_asking(fake, monkeypatch):
    F.write_token(access_left=0)
    real = schwab._swap_in

    def swap(name, data):
        if name == schwab.TOKEN_FILE:
            raise OSError(28, "full")
        real(name, data)
    monkeypatch.setattr(schwab, "_swap_in", swap)
    assert schwab_data.quotes(["AAPL"])[1] == {"AAPL": "state_error"} and fake.calls == []


def test_a_full_disk_uses_the_fallback_and_sends_nothing(fake, monkeypatch):
    F.write_token(access_left=0)
    monkeypatch.setattr(schwab, "_swap_in", lambda name, data: (_ for _ in ()).throw(OSError(28, "full", "/secret/path")))
    assert schwab_data.quotes(["AAPL"]) == ({}, {"AAPL": "state_error"})
    for call in (lambda: schwab_data.bars("AAPL", "5m", "1d"), lambda: schwab_data.expirations("AAPL"), login):
        with pytest.raises(schwab.SchwabError) as e:
            call()
        assert e.value.code == "state_error" and "/secret" not in str(e.value)
    assert fake.calls == []


@pytest.mark.parametrize("during", ["login", "renewal"])
def test_a_wide_scope_that_cannot_be_recorded_still_stops_the_token(fake, monkeypatch, during):
    F.write_token(access_left=0)
    fake.token["scope"] = "api trading"
    real = schwab._update_state

    def busy(change, reset=False):
        if fake.count("token"):
            raise schwab.SchwabError("busy")
        return real(change, reset=reset)
    monkeypatch.setattr(schwab, "_update_state", busy)
    with pytest.raises(schwab.SchwabError) as e:
        login() if during == "login" else schwab.renew()
    assert e.value.code == "scope_blocked"
    monkeypatch.setattr(schwab, "_update_state", real)
    assert (schwab.status()["state"], schwab.status()["reason"]) == ("scope_blocked", "api trading")
    fake.calls.clear()
    assert schwab_data.quotes(["AAPL"])[1] == {"AAPL": "scope_blocked"} and fake.calls == []
    fake.token["scope"] = "api"
    login()
    assert schwab.status()["state"] == "connected"


def test_a_pause_from_a_wrong_clock_is_ignored(fake):
    schwab._update_state(lambda s: s.update(paused_until=time.time() + 30 * 86400))
    assert "AAPL" in schwab_data.quotes(["AAPL"])[0] and schwab.status()["paused_until_utc"] is None


def test_every_request_respects_the_pause_itself(fake):
    schwab._update_state(lambda s: s.update(paused_until=time.time() + 50))
    with pytest.raises(schwab.SchwabError) as e:
        schwab._take_slot()
    assert e.value.code == "paused"


def test_threads_renew_once(fake):
    F.write_token(access_left=0)
    fake.script["token"] = lambda p, d: time.sleep(0.1) or fake.token
    ts = [threading.Thread(target=schwab.renew) for _ in range(5)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert fake.count("token") == 1


def test_two_processes_renew_once_and_share_the_limit(fake, tmp_path):
    """Real processes: one renewal in total, and 60 requests a minute together."""
    F.write_token(access_left=0)
    script = tmp_path / "p.py"
    script.write_text(
        "import sys, time, json\n"
        f"sys.path[:0] = [{str(ROOT)!r}, {str(ROOT / 'tests')!r}]\n"
        "import fakes_schwab as F\nfrom stocklens import schwab\n"
        "f = F.FakeSchwab(); schwab.transport = f\n"
        "f.script['token'] = lambda p, d: time.sleep(0.3) or f.token\n"
        "n = 0\n"
        "for i in range(40):\n"
        "    try: schwab.get('quotes', {'symbols': 'AAPL'}); n += 1\n"
        "    except schwab.SchwabError as e: assert e.code == 'rate_limited', e.code\n"
        "print(json.dumps([n, f.count('token')]))\n")
    ps = [subprocess.Popen([sys.executable, script], stdout=subprocess.PIPE, stderr=subprocess.PIPE) for _ in "ab"]
    out = [p.communicate(timeout=60) for p in ps]
    got = [json.loads(o) for o, _e in out if o] or pytest.fail(str(out))
    assert len(got) == 2, out
    assert sum(g[0] for g in got) == 59 and sum(g[1] for g in got) == 1        # the renewal counts too


@pytest.mark.parametrize("change", ["login", "logout"])
def test_a_login_or_logout_during_a_renewal_wins(fake, change):
    F.write_token(access_left=0)
    path = schwab.folder() / schwab.TOKEN_FILE

    def meanwhile(params, data):
        if change == "logout":
            path.unlink()
        else:
            F.write_token(login_id="login2", access="ACCESS-OF-NEW-LOGIN")
        return fake.token
    fake.script["token"] = meanwhile
    with pytest.raises(schwab.SchwabError):
        schwab.renew()
    if change == "logout":
        assert not path.exists()
    else:
        assert schwab._token()["access_token"] == "ACCESS-OF-NEW-LOGIN"


def test_a_busy_lock_uses_the_fallback(fake, monkeypatch):
    F.write_token(access_left=0)
    with schwab._lock(schwab.TOKEN_LOCK):
        real = schwab._lock
        monkeypatch.setattr(schwab, "_lock", lambda name, wait=0.05: real(name, 0.05))
        assert schwab_data.quotes(["AAPL"])[1] == {"AAPL": "busy"}


def test_logging_in_again_needs_no_restart_and_clears_the_cache(fake):
    F.write_token(age=8 * 86400)
    assert schwab_data.quotes(["AAPL"])[1] == {"AAPL": "expired"}
    login()                                                     # as another process would: files only
    assert "AAPL" in schwab_data.quotes(["AAPL"])[0]
    n = fake.count("quotes")
    schwab_data.quotes(["AAPL"])
    assert fake.count("quotes") == n                            # cached
    login()
    schwab_data.quotes(["AAPL"])
    assert fake.count("quotes") == n + 1                        # a new login does not see the old cache
    schwab.logout()
    assert schwab_data.quotes(["AAPL"]) == ({}, {"AAPL": "login_needed"})


def test_leftovers_of_a_crashed_write_are_removed(fake):
    left = schwab.folder() / (schwab.TOKEN_FILE + ".abc.tmp")
    left.write_text("x")
    login()
    assert not left.exists()


# -- limits and pauses --------------------------------------------------------------- #
@pytest.mark.parametrize("headers, wait", [({}, 60), ({"retry-after": "120"}, 120), ({"retry-after": "99999"}, 900),
                                           ({"retry-after": "soon"}, 60), ({"retry-after": "nan"}, 60)])
def test_429_pauses_every_process(fake, headers, wait):
    fake.script["quotes"] = (429, headers, b"")
    assert schwab_data.quotes(["AAPL"])[1] == {"AAPL": "rate_limited"}
    assert state()["paused_until"] == pytest.approx(time.time() + wait, abs=5)
    assert schwab_data.quotes(["AAPL"])[1] == {"AAPL": "paused"} and fake.count("quotes") == 1
    s = schwab.status()
    assert s["state"] == "unavailable" and s["paused_until_utc"]


def test_three_failures_in_a_row_pause_for_a_minute(fake):
    fake.script["quotes"] = requests.ConnectTimeout("https://secret")
    codes = [schwab_data.quotes(["AAPL"])[1]["AAPL"] for _ in range(4)]
    assert codes == ["timeout"] * 3 + ["paused"] and fake.count("quotes") == 3
    schwab._update_state(lambda s: s.update(paused_until=0))
    assert schwab_data.quotes(["AAPL"])[1] == {"AAPL": "timeout"}
    assert schwab_data.quotes(["AAPL"])[1] == {"AAPL": "paused"}        # still in a row: one more is enough
    schwab._update_state(lambda s: s.update(paused_until=0))
    fake.script.clear()
    assert "AAPL" in schwab_data.quotes(["AAPL"])[0]
    assert schwab.status()["state"] == "connected"              # a success ends "unavailable"


@pytest.mark.parametrize("answer, code", [
    (requests.ReadTimeout("x"), "timeout"), (requests.ConnectionError("x"), "connection"), (OSError("x"), "connection"),
    (500, "server_error"), (503, "server_error"), (403, "refused"), (400, "refused"), (404, "unknown_symbol"),
    ((200, {}, b"<html>"), "bad_reply"), ((200, {}, b"[]"), "bad_reply"), ((200, {}, b""), "bad_reply"),
    ({}, "unknown_symbol"), ({"AAPL": None}, "unknown_symbol"), ({"AAPL": {"symbol": "MSFT"}}, "unknown_symbol"),
    ({"AAPL": {"symbol": "AAPL"}}, "no_data")])
def test_every_failure_has_a_fixed_code(fake, answer, code):
    fake.script["quotes"] = answer
    assert schwab_data.quotes(["AAPL"]) == ({}, {"AAPL": code})
    assert code in schwab.MESSAGES


# -- secrets --------------------------------------------------------------------------- #
def test_secrets_appear_nowhere_but_in_their_files(fake, caplog, capsys):
    caplog.set_level(logging.DEBUG)
    F.write_token(access_left=0)
    texts = []
    for answer in (requests.ConnectionError(f"{F.SECRET} {F.ACCESS}"), (200, {}, f"<{F.ACCESS}".encode()), 401, 400,
                   None):
        fake.script["token"] = answer
        for call in (lambda: schwab.renew(), lambda: login(), lambda: schwab.get("quotes", {"symbols": "AAPL"})):
            try:
                call()
            except schwab.SchwabError as exc:
                import traceback
                texts.append("".join(traceback.format_exception(exc)) + repr(exc))
                seen = exc
                while seen is not None:                         # nor in the hidden original errors
                    texts.append(repr(seen) + repr(vars(seen)) + repr(getattr(seen, "doc", "")))
                    seen = seen.__context__
        schwab._update_state(lambda s: s.update(paused_until=0, rejected_login=None))
    texts += [json.dumps(schwab.status()), repr(schwab.credentials()), caplog.text, *capsys.readouterr(), F.tree_text()]
    assert schwab_cli.run("status") == 0
    texts += capsys.readouterr()
    for m in F.MARKERS:
        assert not any(m in t for t in texts), m


# -- status ------------------------------------------------------------------------------ #
DAY = 86400


@pytest.mark.parametrize("left, want, days, hours", [
    (7 * DAY, "connected", 7, 168), (48 * 3600 + 1, "connected", 2, 48), (48 * 3600, "expiring", 2, 48),
    (DAY, "expiring", 1, 24), (DAY - 1, "expiring", 0, 23), (1, "expiring", 0, 0), (0, "expired", 0, 0),
    (-5, "expired", 0, 0)])
def test_days_left(fake, monkeypatch, left, want, days, hours):
    now = 1_800_000_000.0
    monkeypatch.setattr(schwab, "_now", lambda: now)
    p = schwab.folder() / schwab.TOKEN_FILE
    t = json.loads(p.read_text())
    t["login_at"] = now + left - 7 * DAY
    p.write_text(json.dumps(t))
    s = schwab.status()
    assert (s["state"], s["days_left"], s["hours_left"]) == (want, days, hours)


def test_a_clock_set_back_means_expired(fake):
    F.write_token(age=-3600)
    assert schwab.status()["state"] == "expired"


def test_state_order(fake):
    F.write_token(age=8 * DAY)
    schwab._update_state(lambda s: s.update(scope_blocked="wide", paused_until=time.time() + 50))
    assert schwab.status()["state"] == "scope_blocked"
    schwab._update_state(lambda s: s.pop("scope_blocked"))
    assert schwab.status()["state"] == "expired"
    F.write_token(age=6 * DAY)
    s = schwab.status()
    assert s["state"] == "expiring" and s["paused_until_utc"]
    F.write_token()
    assert schwab.status()["state"] == "unavailable"
    (schwab.folder() / schwab.TOKEN_FILE).unlink()
    assert schwab.status()["state"] == "login_needed"
    assert fake.calls == []


# -- the owner's check --------------------------------------------------------------------- #
@pytest.fixture
def check(fake, monkeypatch, capsys):
    monkeypatch.setattr(schwab_cli, "_interactive", lambda: True)
    from datetime import datetime, timezone
    days = F.weekdays_back(240)
    daily = [{"open": 1, "high": 1, "low": 1, "close": 600.0, "volume": 1,
              "datetime": F.ms(datetime(d.year, d.month, d.day, 1, tzinfo=F.NY))} for d in days]
    daily[-1]["close"] = fake.last_close = 605.0
    fake.previous_close, fake.daily = 600.0, daily
    monkeypatch.setattr("stocklens.monitor.session_open", lambda *a: False)
    monkeypatch.setattr(schwab_cli, "_yahoo_daily", lambda s: {d: (600.0, 590.0) for d in days})
    fake.quoted = {s: 100.0 for s in map(schwab_data.schwab_symbol, schwab_cli.SYMBOLS)}
    at = datetime.combine(days[-1], datetime.min.time(), F.NY).replace(hour=15)

    def quotes(params, data):
        r = F.quote_reply(params["symbols"].split(","), at=at.astimezone(timezone.utc), prices=fake.quoted)
        r["SPY"]["quote"]["closePrice"] = fake.previous_close
        return r

    def history(params, data):
        if params["frequencyType"] == "daily":
            return {"symbol": "SPY", "candles": daily}
        return 400 if params["frequency"] == 60 else fake._pricehistory(params, data)
    fake.script.update(quotes=quotes, pricehistory=history)

    def run():
        code = schwab_cli.run("check")
        out = "".join(capsys.readouterr())
        assert not any(m in out for m in F.MARKERS)
        return code, dict(re.findall(r"^(U\d+)\s+(confirmed|WRONG|INCONCLUSIVE|cannot be checked here)", out, re.M)), out
    return run


def test_check_prints_one_line_for_every_unverified_item(fake, check):
    code, verdicts, out = check()
    listed = re.findall(r"^\| (U\d+) \|", (ROOT / "docs/v087-contract.md").read_text(), re.M)
    assert list(verdicts) == listed == [f"U{i}" for i in range(1, 19)]
    unsure = {k for k, v in verdicts.items() if v != "confirmed"}
    assert code == 0 and unsure == {"U4", "U6"}, out
    assert len(fake.calls) <= 12 and fake.calls[0][0] == "token"


def test_check_stops_at_a_wider_scope(fake, check):
    fake.token["scope"] = "api trading"
    code, verdicts, out = check()
    assert code == 3 and verdicts == {} and "wider than market data" in out and len(fake.calls) == 1


def test_check_reports_wrong_assumptions(fake, check):
    fake.quoted.pop("BRK/B")
    fake.token["expires_in"] = 7200
    fake.script["chains"] = lambda p, d: {**F.chain_reply("AAPL", p["fromDate"], iv=0.3), "isDelayed": None}
    code, verdicts, out = check()
    wrong = {k for k, v in verdicts.items() if v == "WRONG"}
    assert code == 1 and wrong == {"U3", "U7", "U10", "U11", "U14"}, out


SKIP = "cannot be checked here"


def _date(p, d, text):
    return {"expirationList": [{"expirationDate": e + text} for e in F.expiries()]}


@pytest.mark.parametrize("item, want, change", [
    ("U12", "WRONG", lambda f, m: setattr(f, "previous_close", 605.0)),              # today's close
    ("U12", SKIP, lambda f, m: m.setattr("stocklens.monitor.session_open", lambda *a: True)),
    ("U3", SKIP, lambda f, m: f.token.pop("expires_in")),
    ("U17", "WRONG", lambda f, m: f.script.update(expirationchain=lambda p, d: _date(p, d, "T00:00:00Z"))),
    ("U18", "WRONG", lambda f, m: f.script.update(chains=lambda p, d: F.chain_reply("AAPL", "2028-01-21"))),
    ("U9", SKIP, lambda f, m: f.script.update(pricehistory=400)),
    ("U12", SKIP, lambda f, m: setattr(f, "previous_close", 602.4)),
    ("U12", SKIP, lambda f, m: (f.daily[-1].update(close=610.0), setattr(f, "previous_close", 603.0))),
    ("U12", SKIP, lambda f, m: (f.daily[-1].update(close=610.0), setattr(f, "previous_close", 607.0))),
])
def test_check_never_confirms_what_it_did_not_see(fake, check, monkeypatch, item, want, change):
    change(fake, monkeypatch)
    code, verdicts, out = check()
    assert verdicts[item] == want and code == 1, out
    assert ("NOT COMPLETE" if want == SKIP else "needs an amendment") in out


def _chain(p, **kw):
    r = {**F.chain_reply("AAPL", p["fromDate"]), **kw}
    for side in ("callExpDateMap", "putExpDateMap"):
        for strikes in r[side].values():
            strikes.pop("230.0")                                 # the contract without a volatility
    return r


@pytest.mark.parametrize("change", [
    lambda f: (f.daily[-1].update(close=605.0), setattr(f, "previous_close", 601.1)),
    lambda f: f.script.update(pricehistory=lambda p, d, old=f.script["pricehistory"]: 404 if p["frequency"] == 60 else old(p, d)),
    lambda f: f.script.update(chains=lambda p, d: _chain(p, underlyingPrice=None)),
])
def test_check_does_not_reject_what_the_app_accepts(fake, check, change):
    change(fake)
    code, verdicts, out = check()
    assert code == 0 and "WRONG" not in out and "NOT COMPLETE" not in out, out


@pytest.mark.parametrize("last, reported, want", [
    # closes 600 and `last`; ranges of 0.2% around each: 598.80-601.20 and, for 610, 608.78-611.22
    (610.0, 601.19, "confirmed"), (610.0, 598.81, "confirmed"), (610.0, 601.21, SKIP), (610.0, 598.79, SKIP),
    (610.0, 608.79, "WRONG"), (610.0, 611.21, "WRONG"), (610.0, 608.77, SKIP), (610.0, 611.23, SKIP),
    # too small a move (the ranges touch up to 602.40): never confirmed, never WRONG, whatever is reported
    (600.0, 600.0, "INCONCLUSIVE"), (600.6, 600.0, "INCONCLUSIVE"), (600.6, 600.6, "INCONCLUSIVE"),
    (602.4, 600.0, "INCONCLUSIVE"), (602.4, 602.4, "INCONCLUSIVE"), (597.7, 597.7, "INCONCLUSIVE"),
    (602.5, 600.0, "confirmed"), (602.5, 602.5, "WRONG"), (597.5, 597.5, "WRONG"),
])
def test_check_previous_close_limits(fake, check, last, reported, want):
    fake.daily[-1].update(close=last)
    fake.previous_close = reported
    code, verdicts, out = check()
    assert verdicts["U12"] == want, out
    assert code == (0 if want in ("confirmed", "INCONCLUSIVE") else 1)
    if want == "INCONCLUSIVE":
        assert "15 confirmed, 0 wrong, 1 inconclusive (U12), 2 not checked (U4, U6)." in out
        assert "too little to tell" in out and "U12 is not confirmed yet" in out
        assert "WRONG" not in out and "NOT COMPLETE" not in out


def test_check_with_schwab_down_is_not_complete(fake, check):
    fake.script.update(quotes=503, pricehistory=503, expirationchain=503, chains=503)
    code, verdicts, out = check()
    assert code == 1 and "NOT COMPLETE" in out and verdicts["U1"] == SKIP and "0 wrong" in out


# -- isolation of scripts and gates ----------------------------------------------------------- #
def test_scripts_and_gates_never_use_the_owners_login():
    gate = (ROOT / "scripts/run-gates.sh").read_text()
    assert gate.index("export STOCKLENS_SCHWAB_DIR") < gate.index("-m pytest") and "mktemp -d" in gate
    for p in ROOT.glob("scripts/**/*.py"):
        text = p.read_text()
        first = re.search(r"^\s*from stocklens", text, re.M)
        if first:
            assert 'os.environ["STOCKLENS_SCHWAB_DIR"]' in text[:first.start()], p
