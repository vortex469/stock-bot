"""Schwab Market Data client: login, tokens and the only requests allowed
(contract docs/v087-contract.md §2-§4).

Read-only market data. ``ENDPOINTS`` is the complete list of requests this
program can send to Schwab: there is no account, order or trading address,
and :func:`_send` refuses anything that is not a name from that list.

Secrets live in ``~/.config/stock-analyst/`` (or ``STOCKLENS_SCHWAB_DIR``) and
are read at each use, so a new login needs no restart. They never appear in
an exception, a log line or a return value meant for display: errors carry a
fixed code and a fixed text.
"""
from __future__ import annotations

import base64
import contextlib
import fcntl
import hmac
import json
import os
import re
import secrets
import tempfile
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

HOST = "https://api.schwabapi.com"
# name -> (method, path). The complete list (contract §2.2).
ENDPOINTS = {
    "token": ("POST", "/v1/oauth/token"),
    "quotes": ("GET", "/marketdata/v1/quotes"),
    "pricehistory": ("GET", "/marketdata/v1/pricehistory"),
    "expirationchain": ("GET", "/marketdata/v1/expirationchain"),
    "chains": ("GET", "/marketdata/v1/chains"),
}
AUTHORIZE_URL = HOST + "/v1/oauth/authorize"    # printed for the owner, never requested

ENV_FILE, TOKEN_FILE, STATE_FILE = "schwab.env", "schwab_token.json", "schwab_state.json"
PROBE_FILE = "schwab_probe.json"                # written and deleted before a login
TOKEN_LOCK, STATE_LOCK = "schwab_token.lock", "schwab_state.lock"
NAMES = ("SCHWAB_APP_KEY", "SCHWAB_APP_SECRET", "SCHWAB_CALLBACK_URL")
_CALLBACK = re.compile(r"https://127\.0\.0\.1(?::\d{1,5})?(?:/[^?#\s]*)?\Z")

LOGIN_SECONDS = 7 * 86400
WARN_SECONDS = 48 * 3600
RENEW_MARGIN = 120
LOCK_WAIT = 5.0
CALLS_PER_MINUTE = 60
MAX_REPLY = 10 * 1024 * 1024
CONNECT_TIMEOUT, READ_TIMEOUT, TOTAL_TIMEOUT = 5, 10, 30
OUTAGE_FAILURES, OUTAGE_PAUSE = 3, 60
MAX_PAUSE = 900

# code -> fixed text. Never Schwab's own error text.
MESSAGES = {
    "not_configured": "Schwab is not set up",
    "config_error": "Schwab settings are not usable",
    "scope_blocked": "Schwab access is wider than market data; Schwab is switched off",
    "login_needed": "Schwab login needed",
    "expired": "Schwab login expired",
    "paused": "Schwab is paused after errors",
    "rate_limited": "Schwab rate limit reached",
    "timeout": "Schwab did not answer in time",
    "connection": "Schwab could not be reached",
    "server_error": "Schwab reported a server error",
    "unauthorized": "Schwab refused the access token",
    "refused": "Schwab refused the request",
    "bad_reply": "Schwab sent an unusable reply",
    "unknown_symbol": "Schwab does not know this symbol",
    "no_data": "Schwab returned no data",
    "busy": "another StockLens process is using the Schwab login",
    "state_error": "the Schwab login or state file cannot be read or written",
    "forbidden": "this request is not on the list of allowed Schwab requests",
    "login_failed": "Schwab did not accept the login",
}
# Failures that say something about Schwab's health (shown as "unavailable").
_HEALTH = {"timeout", "connection", "server_error", "rate_limited", "unauthorized", "bad_reply"}
_OUTAGE = {"timeout", "connection", "server_error"}


class SchwabError(RuntimeError):
    """A failure with a fixed ``code``; ``detail`` is our own text, never a reply."""

    def __init__(self, code: str, detail: str = ""):
        self.code, self.detail = code, detail
        super().__init__(MESSAGES[code] + (f": {detail}" if detail else ""))


@dataclass(frozen=True)
class Credentials:
    key: str = field(repr=False)
    secret: str = field(repr=False)
    callback: str = field(repr=False)


def _now() -> float:
    return time.time()


def _iso(ts) -> str | None:
    return None if ts is None else datetime.fromtimestamp(ts, timezone.utc).isoformat(timespec="seconds")


# --------------------------------------------------------------------------- #
# files
# --------------------------------------------------------------------------- #
def folder() -> Path:
    """Resolved at each call, so tests and gates can point it elsewhere."""
    return Path(os.environ.get("STOCKLENS_SCHWAB_DIR") or Path.home() / ".config" / "stock-analyst")


def _read_private(name: str) -> str | None:
    """Text of a file only the owner can read; None when it does not exist."""
    try:
        fd = os.open(folder() / name, os.O_RDONLY)
    except (FileNotFoundError, NotADirectoryError):
        return None
    except OSError:
        raise SchwabError("config_error", f"{name} cannot be read") from None
    with os.fdopen(fd, "rb") as f:
        st = os.fstat(f.fileno())
        if st.st_mode & 0o077 or st.st_uid != os.getuid():
            raise SchwabError("config_error", f"{name} can be read by others; run: chmod 600 on it")
        text = None
        with contextlib.suppress(OSError, UnicodeDecodeError):
            text = f.read(65536).decode("utf-8")
    if text is None:                    # raised here, so the error does not hold the file's bytes
        raise SchwabError("config_error", f"{name} cannot be read")
    return text


def _write_private(name: str, data: dict) -> None:
    """Mode 600 from creation, swapped in whole. SchwabError when impossible."""
    try:
        _swap_in(name, data)
    except OSError:
        raise SchwabError("state_error") from None


def _swap_in(name: str, data: dict) -> None:
    target = folder() / name
    fd, tmp = tempfile.mkstemp(prefix=name + ".", suffix=".tmp", dir=folder())    # mkstemp: 0600
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(data, f)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, target)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def _remove_leftovers() -> None:
    """Temporary token files of a crashed write (called under the token lock)."""
    for p in folder().glob(TOKEN_FILE + ".*.tmp"):
        with contextlib.suppress(OSError):
            p.unlink()


@contextlib.contextmanager
def _lock(name: str, wait: float = LOCK_WAIT):
    """One holder at a time, across threads and processes."""
    try:
        fd = os.open(folder() / name, os.O_RDWR | os.O_CREAT | os.O_CLOEXEC, 0o600)
    except OSError:
        raise SchwabError("state_error") from None
    try:
        deadline = time.monotonic() + wait
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise SchwabError("busy") from None
                time.sleep(0.02)
        yield
    finally:
        os.close(fd)                                # releases the lock


def configured() -> bool:
    return (folder() / ENV_FILE).exists()


def credentials() -> Credentials:
    text = _read_private(ENV_FILE)
    if text is None:
        raise SchwabError("not_configured")
    values = {}
    for line in text.splitlines():
        name, eq, value = line.strip().partition("=")
        if eq and name.strip() in NAMES:
            value = value.strip()
            if len(value) > 1 and value[0] == value[-1] and value[0] in "\"'":
                value = value[1:-1]
            values[name.strip()] = value
    missing = [n for n in NAMES if not values.get(n)]
    if missing:
        raise SchwabError("config_error", f"missing in {ENV_FILE}: {', '.join(missing)}")
    creds = Credentials(*(values[n] for n in NAMES))
    if not _CALLBACK.match(creds.callback):
        raise SchwabError("config_error", "SCHWAB_CALLBACK_URL must start with https://127.0.0.1")
    return creds


def _token() -> dict | None:
    """The stored token, or None. A damaged or unsafe file means a new login."""
    try:
        text = _read_private(TOKEN_FILE)
    except SchwabError as exc:
        raise SchwabError("login_needed", exc.detail) from None
    if text is None:
        return None
    try:
        t = json.loads(text)
        ok = (all(isinstance(t[k], str) and t[k] for k in ("access_token", "refresh_token", "login_id"))
              and all(isinstance(t[k], (int, float)) for k in ("access_expires_at", "login_at")))
    except (ValueError, KeyError, TypeError):
        ok = False
    if not ok:
        raise SchwabError("login_needed", f"{TOKEN_FILE} is damaged")
    return t


def _state() -> dict:
    try:
        text = _read_private(STATE_FILE)
        state = {} if text is None else json.loads(text)
        if not isinstance(state, dict):
            raise ValueError
        return state
    except (SchwabError, ValueError):
        raise SchwabError("state_error") from None


def _update_state(change, *, reset: bool = False) -> dict:
    """Apply ``change(state)`` under the state lock. ``reset`` starts afresh."""
    with _lock(STATE_LOCK):
        state = {} if reset else _state()
        change(state)
        _write_private(STATE_FILE, state)
        return state


# --------------------------------------------------------------------------- #
# transport
# --------------------------------------------------------------------------- #
def _requests_transport(method: str, url: str, headers: dict, params: dict | None, data: dict | None):
    """(status, lower-case headers, body). No redirects, no proxies, size-capped."""
    import requests

    with requests.Session() as session:
        session.trust_env = False                   # no proxy variables, no .netrc
        with session.request(method, url, headers=headers, params=params, data=data, stream=True,
                             allow_redirects=False, verify=True,
                             timeout=(CONNECT_TIMEOUT, READ_TIMEOUT)) as r:
            body, deadline = bytearray(), time.monotonic() + TOTAL_TIMEOUT
            for chunk in r.iter_content(65536):
                body += chunk
                if len(body) > MAX_REPLY:
                    raise SchwabError("bad_reply", "reply too large")
                if time.monotonic() > deadline:
                    raise SchwabError("timeout")
            return r.status_code, {k.lower(): v for k, v in r.headers.items()}, bytes(body)


transport = _requests_transport                     # tests replace this


def _send(name: str, headers: dict, params: dict | None = None, data: dict | None = None):
    """The only function that contacts Schwab. ``name`` is a key of ENDPOINTS."""
    if not isinstance(name, str) or name not in ENDPOINTS:
        raise SchwabError("forbidden")
    method, path = ENDPOINTS[name]
    import requests

    try:
        return transport(method, HOST + path, {"Accept": "application/json", **headers}, params, data)
    except SchwabError:
        raise
    except (requests.Timeout, TimeoutError):
        code = "timeout"
    except Exception:  # noqa: BLE001
        code = "connection"
    raise SchwabError(code)             # raised here: the original error may hold the request


def _object(body: bytes) -> dict:
    reply = None
    with contextlib.suppress(ValueError, RecursionError):       # the original error holds the body
        reply = json.loads(body)
    if not isinstance(reply, dict):
        raise SchwabError("bad_reply")
    return reply


# --------------------------------------------------------------------------- #
# tokens
# --------------------------------------------------------------------------- #
def _wide_scope(reply: dict) -> str | None:
    """The scope text when it is anything but empty or ``api`` (contract §2.4)."""
    scope = reply.get("scope")
    text = " ".join(map(str, scope)) if isinstance(scope, (list, tuple)) else str(scope or "")
    text = text.strip()
    return None if text.lower() in ("", "api") else re.sub(r"[^\w .:/-]", "?", text)[:120]


def _block(scope: str, reset: bool = False):
    """Stop every process (call with the token lock held). If that cannot be
    recorded in the state file, the stored token itself is marked; if that
    fails too, it is deleted."""
    try:
        _update_state(lambda s: s.update(scope_blocked=scope), reset=reset)
    except SchwabError:
        try:
            token = _token()
            if token:
                _write_private(TOKEN_FILE, dict(token, scope_blocked=scope))
        except SchwabError:
            with contextlib.suppress(OSError):
                (folder() / TOKEN_FILE).unlink()
    raise SchwabError("scope_blocked", scope)


def _ask_token(creds: Credentials, form: dict) -> dict:
    basic = base64.b64encode(f"{creds.key}:{creds.secret}".encode()).decode()
    status, headers, body = _send("token", {"Authorization": "Basic " + basic}, data=form)
    if status in (400, 401):
        raise SchwabError("login_failed")
    if status == 429:
        with contextlib.suppress(SchwabError):      # a login must also work with a damaged state file
            _record_failure("rate_limited", _retry_after(headers))
        raise SchwabError("rate_limited")
    if status == 403:                               # a firewall, not a verdict on the login
        with contextlib.suppress(SchwabError):
            _record_failure("refused")
        error = SchwabError("refused")
        error.no_token = True                       # so no other request can work either
        raise error
    if status >= 500:
        raise SchwabError("server_error")
    if status != 200:
        raise SchwabError("bad_reply")
    reply = _object(body)
    if not isinstance(reply.get("access_token"), str) or not reply["access_token"]:
        raise SchwabError("bad_reply")
    return reply


def _seconds(reply: dict) -> float | None:
    """``expires_in`` of a token reply; None when it does not say."""
    try:
        seconds = float(reply.get("expires_in"))
    except (TypeError, ValueError):
        return None
    return min(seconds, 86400.0) if seconds > 0 else None


def _expires_at(reply: dict) -> float:
    return _now() + (_seconds(reply) or 1800)


def _blocked(token: dict | None, state: dict) -> str | None:
    """The scope text that switched Schwab off, or None."""
    return state.get("scope_blocked") or (token or {}).get("scope_blocked")


def _login_problem(token: dict | None, state: dict) -> str | None:
    """Why this login cannot be used (contract §6.1 order), or None."""
    if _blocked(token, state):
        return "scope_blocked"
    if token is None:
        return "login_needed"
    age = _now() - token["login_at"]
    if age < 0 or age >= LOGIN_SECONDS or state.get("rejected_login") == token["login_id"]:
        return "expired"
    return None


def ready() -> dict:
    """The token of a usable login; raises SchwabError otherwise. Local files only."""
    credentials()
    state, token = _state(), _token()
    problem = _login_problem(token, state)
    if problem:
        raise SchwabError(problem, _blocked(token, state) if problem == "scope_blocked" else "")
    return token


def renew(used: str | None = None) -> dict:
    """A token whose access part is valid. ``used`` is one Schwab just refused;
    if another process has already replaced it, nothing is sent."""
    creds = credentials()
    with _lock(TOKEN_LOCK):
        token = ready()
        if token["access_token"] != used and token["access_expires_at"] - _now() > RENEW_MARGIN:
            return token
        _remove_leftovers()
        _write_private(TOKEN_FILE, token)           # can we store a renewal? if not, do not ask for one
        _take_slot()
        try:
            reply = _ask_token(creds, {"grant_type": "refresh_token", "refresh_token": token["refresh_token"]})
        except SchwabError as exc:
            if exc.code == "login_failed":
                _update_state(lambda s: s.update(rejected_login=token["login_id"]))
                raise SchwabError("expired", "rejected by Schwab") from None
            raise
        wide = _wide_scope(reply)
        if wide:
            _block(wide)
        current = _token()                          # deleted or replaced meanwhile: discard ours
        if current is None or current["login_id"] != token["login_id"]:
            raise SchwabError("login_needed")
        fresh = dict(token, access_token=reply["access_token"], access_expires_at=_expires_at(reply),
                     expires_in=_seconds(reply))
        if isinstance(reply.get("refresh_token"), str) and reply["refresh_token"]:
            fresh["refresh_token"] = reply["refresh_token"]
        _write_private(TOKEN_FILE, fresh)
        return fresh


def authorize_url(creds: Credentials, state: str) -> str:
    return AUTHORIZE_URL + "?" + urlencode({
        "response_type": "code", "client_id": creds.key, "redirect_uri": creds.callback, "state": state})


def finish_login(creds: Credentials, state: str, pasted: str) -> float:
    """Check the pasted redirect address, exchange its code, store the token.
    Returns the time the login expires. Errors never repeat the address."""
    got, want = None, urlsplit(creds.callback)
    with contextlib.suppress(ValueError):           # the original error may hold the address
        got = urlsplit(pasted.strip())
        query = parse_qs(got.query, keep_blank_values=True)
    if got is None:
        raise SchwabError("login_failed", "that is not a web address")
    if (got.scheme, got.netloc, got.path or "/") != (want.scheme, want.netloc, want.path or "/"):
        raise SchwabError("login_failed", "the address does not start with your callback URL")
    if query.get("error"):
        raise SchwabError("login_failed", "Schwab reported that access was not granted")
    states, codes = query.get("state", []), query.get("code", [])
    if len(states) != 1 or not hmac.compare_digest(states[0].encode(), state.encode()):
        raise SchwabError("login_failed", "the address belongs to another login attempt; start again")
    if len(codes) != 1 or not codes[0]:
        raise SchwabError("login_failed", "the address contains no login code")
    with _lock(TOKEN_LOCK):
        _remove_leftovers()
        _write_private(PROBE_FILE, {})              # the code works once: find a full disk first
        with contextlib.suppress(OSError):
            (folder() / PROBE_FILE).unlink()
        reply = _ask_token(creds, {"grant_type": "authorization_code", "code": codes[0],
                                   "redirect_uri": creds.callback})
        wide = _wide_scope(reply)
        if wide:
            _block(wide, reset=True)
        if not isinstance(reply.get("refresh_token"), str) or not reply["refresh_token"]:
            raise SchwabError("bad_reply")
        now = _now()
        _write_private(TOKEN_FILE, {
            "access_token": reply["access_token"], "refresh_token": reply["refresh_token"],
            "access_expires_at": _expires_at(reply), "login_at": now, "login_id": secrets.token_hex(8)})
        _update_state(lambda s: None, reset=True)   # clears block, rejection, pause and failure
        return now + LOGIN_SECONDS


def logout() -> bool:
    """Delete the token. True if there was one."""
    if not (folder() / TOKEN_FILE).exists():
        return False
    with _lock(TOKEN_LOCK):
        _remove_leftovers()
        try:
            (folder() / TOKEN_FILE).unlink()
            return True
        except FileNotFoundError:
            return False


# --------------------------------------------------------------------------- #
# market-data requests
# --------------------------------------------------------------------------- #
def _paused(state: dict) -> bool:
    """A pause further ahead than we ever set one comes from a changed clock."""
    return 0 < state.get("paused_until", 0) - _now() <= MAX_PAUSE


def _take_slot() -> None:
    """Count this request against 60 per minute, shared by all processes."""
    def take(state):
        now = _now()
        if _paused(state):
            raise SchwabError("paused")
        calls = [t for t in state.get("calls", []) if now - 60 < t <= now]
        if len(calls) >= CALLS_PER_MINUTE:
            raise SchwabError("rate_limited")
        state["calls"] = calls + [now]
    _update_state(take)


def _record_failure(code: str, pause: float | None = None) -> None:
    def note(state):
        state["last_failure"] = {"code": code, "at": _now()}
        state["failures"] = state.get("failures", 0) + 1 if code in _OUTAGE else 0
        wait = pause if pause is not None else OUTAGE_PAUSE if state["failures"] >= OUTAGE_FAILURES else None
        if wait is not None:            # the count stays: one more failure after the pause pauses again
            state["paused_until"] = _now() + wait
    _update_state(note)


def _record_success() -> None:
    state = _state()
    bad = (state.get("last_failure") or {}).get("at", 0) >= state.get("last_success", 0)
    if bad or state.get("failures") or _now() - state.get("last_success", 0) > 30:
        _update_state(lambda s: s.update(last_success=_now(), failures=0, last_failure=None))


def _retry_after(headers: dict) -> float:
    try:
        wait = float(headers.get("retry-after"))
    except (TypeError, ValueError):
        return OUTAGE_PAUSE
    return min(max(wait, 1), MAX_PAUSE) if wait == wait else OUTAGE_PAUSE


def get(name: str, params: dict) -> dict:
    """One market-data request (a GET name of ENDPOINTS). Raises SchwabError."""
    if not isinstance(name, str) or ENDPOINTS.get(name, ("",))[0] != "GET":
        raise SchwabError("forbidden")
    token = ready()
    if _paused(_state()):
        raise SchwabError("paused")
    try:
        if token["access_expires_at"] - _now() <= RENEW_MARGIN:
            token = renew()
        for attempt in (0, 1):
            _take_slot()
            status, headers, body = _send(name, {"Authorization": "Bearer " + token["access_token"]}, params)
            if status != 401 or attempt:
                break
            token = renew(used=token["access_token"])
        if status == 401:
            raise SchwabError("unauthorized")
        if status == 429:
            _record_failure("rate_limited", _retry_after(headers))
            raise SchwabError("rate_limited")
        if status >= 500:
            raise SchwabError("server_error")
        if status == 404:
            raise SchwabError("unknown_symbol")
        if 400 <= status < 500:
            raise SchwabError("refused")
        if status != 200:
            raise SchwabError("bad_reply")
        reply = _object(body)
    except SchwabError as exc:
        if exc.code in _HEALTH - {"rate_limited"}:                      # that one is recorded above
            _record_failure(exc.code)
        elif exc.code in ("unknown_symbol", "refused") and _state().get("failures"):
            _update_state(lambda s: s.update(failures=0))               # Schwab answered: not "in a row"
        raise
    _record_success()
    return reply


# --------------------------------------------------------------------------- #
# status (local files only)
# --------------------------------------------------------------------------- #
def status() -> dict:
    """Contract §6.1. Never contacts Schwab; contains no secret and no path."""
    out = {"state": "not_configured", "reason": None, "login_expires_at_utc": None, "days_left": None,
           "hours_left": None, "last_success_utc": None, "last_failure": None, "paused_until_utc": None}
    try:
        credentials()
    except SchwabError as exc:
        return dict(out, state=exc.code, reason=exc.detail or None)
    try:
        state = _state()
    except SchwabError as exc:
        state, out["reason"] = {}, str(exc)
    failure = state.get("last_failure")
    paused = _paused(state)
    out["last_success_utc"] = _iso(state.get("last_success"))
    out["last_failure"] = failure and {"code": failure["code"], "at_utc": _iso(failure["at"])}
    out["paused_until_utc"] = _iso(state["paused_until"]) if paused else None
    try:
        token = _token()
    except SchwabError as exc:
        if state.get("scope_blocked"):
            return dict(out, state="scope_blocked", reason=state["scope_blocked"])
        return dict(out, state="login_needed", reason=exc.detail)
    problem = _login_problem(token, state)
    if token and problem != "scope_blocked":
        expires = token["login_at"] + LOGIN_SECONDS
        left = 0 if problem == "expired" else max(0, expires - _now())
        out.update(login_expires_at_utc=_iso(expires), days_left=int(left // 86400), hours_left=int(left // 3600))
        if not problem:
            if left <= WARN_SECONDS:
                return dict(out, state="expiring")
            return dict(out, state="unavailable" if paused or failure or out["reason"] else "connected")
    return dict(out, state=problem, reason=_blocked(token, state) if problem == "scope_blocked" else out["reason"])
