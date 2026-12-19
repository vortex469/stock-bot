"""Authentication and session management for the StockLens dashboard.

Security model (documented, dependency-free):

- Password: PBKDF2-HMAC-SHA256, 240k iterations, random 16-byte salt.
  The hash + salt live in the dashboard config file (mode 0600) — never in
  source code or the database.
- Sessions: 256-bit random tokens (``secrets.token_urlsafe(32)``), stored
  server-side in ``data/sessions.json`` (mode 0600) so a restart does not
  log everyone out. TTL from ``config.SESSION_TTL_HOURS``.
- Login throttling: at most ``config.LOGIN_MAX_ATTEMPTS`` failed attempts
  per IP within ``config.LOGIN_WINDOW_SECONDS`` (in-memory, per process).
- Cookies: HttpOnly + SameSite=Lax. Set ``Secure`` when serving behind TLS
  (Tailscale serve / reverse proxy) via ``config.DASHBOARD_COOKIE_SECURE``.
- The dashboard binds to ``config.DASHBOARD_HOST`` (default 127.0.0.1).
  Remote access is expected to go through Tailscale; authentication is
  required for every ``/api/*`` route regardless of bind address.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi import HTTPException, Request

from stocklens import config

SESSION_COOKIE = "stocklens_session"
_PBKDF2_ITERATIONS = 240_000
_sessions_lock = threading.Lock()


# --------------------------------------------------------------------------- #
# Password hashing
# --------------------------------------------------------------------------- #
def hash_password(password: str, salt_hex: str | None = None) -> dict:
    """Return {"salt": hex, "hash": hex, "iterations": N} for ``password``."""
    if not password or len(password) < 8:
        raise ValueError("password must be at least 8 characters")
    salt = bytes.fromhex(salt_hex) if salt_hex else secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt,
                             _PBKDF2_ITERATIONS)
    return {"salt": salt.hex(), "hash": dk.hex(),
            "iterations": _PBKDF2_ITERATIONS}


def verify_password(password: str, stored: dict | None) -> bool:
    """Constant-time verification against a stored hash dict."""
    if not stored or not password:
        return False
    try:
        salt = bytes.fromhex(stored["salt"])
        expected = bytes.fromhex(stored["hash"])
        iterations = int(stored.get("iterations", _PBKDF2_ITERATIONS))
    except (KeyError, ValueError, TypeError):
        return False
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    return hmac.compare_digest(dk, expected)


# --------------------------------------------------------------------------- #
# Dashboard config (password hash + Strata settings), mode 0600
# --------------------------------------------------------------------------- #
def load_dashboard_config() -> dict:
    path = config.DASHBOARD_CONFIG_FILE
    if not Path(path).exists():
        return {}
    try:
        return json.loads(Path(path).read_text())
    except (json.JSONDecodeError, OSError):
        return {}


def save_dashboard_config(cfg: dict) -> None:
    path = Path(config.DASHBOARD_CONFIG_FILE)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    # Create the temp file 0600 from the start — the config holds the PBKDF2
    # hash + salt and must never exist world-readable, even transiently.
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as fh:
        fh.write(json.dumps(cfg, indent=2))
    os.replace(tmp, path)


def password_configured() -> bool:
    return bool(load_dashboard_config().get("password", {}).get("hash"))


def set_password(password: str) -> None:
    cfg = load_dashboard_config()
    cfg["password"] = hash_password(password)
    save_dashboard_config(cfg)


def _verify_login_password(password: str) -> bool:
    return verify_password(password, load_dashboard_config().get("password"))


# --------------------------------------------------------------------------- #
# Session store (persisted, TTL-expiring)
# --------------------------------------------------------------------------- #
class SessionStore:
    def __init__(self, path: Path | None = None,
                 ttl_hours: float | None = None):
        # resolved at call time so a redirected config.DATA_DIR is honoured
        self._path = Path(path) if path else config.DATA_DIR / "sessions.json"
        self._ttl = timedelta(hours=ttl_hours or config.SESSION_TTL_HOURS)
        self._lock = threading.Lock()
        self._sessions: dict[str, dict] = {}
        self._load()

    def _load(self) -> None:
        if not self._path.exists():
            return
        try:
            raw = json.loads(self._path.read_text())
        except (json.JSONDecodeError, OSError):
            return
        now = datetime.now(timezone.utc)
        self._sessions = {
            tok: meta for tok, meta in raw.items()
            if _parse_iso(meta.get("expires_utc")) and _parse_iso(meta["expires_utc"]) > now
        }

    def _save(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._path.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as fh:
            fh.write(json.dumps(self._sessions, indent=1))
        os.replace(tmp, self._path)

    def create(self, ip: str = "") -> str:
        token = secrets.token_urlsafe(32)
        expires = datetime.now(timezone.utc) + self._ttl
        with self._lock:
            self._purge()
            self._sessions[token] = {
                "created_utc": datetime.now(timezone.utc).isoformat(),
                "expires_utc": expires.isoformat(),
                "ip": ip,
            }
            self._save()
        return token

    def validate(self, token: str | None) -> bool:
        if not token:
            return False
        with self._lock:
            meta = self._sessions.get(token)
            if meta is None:
                return False
            exp = _parse_iso(meta.get("expires_utc"))
            if exp is None or exp <= datetime.now(timezone.utc):
                self._sessions.pop(token, None)
                self._save()
                return False
            return True

    def revoke(self, token: str | None) -> None:
        if not token:
            return
        with self._lock:
            if self._sessions.pop(token, None) is not None:
                self._save()

    def _purge(self) -> None:
        now = datetime.now(timezone.utc)
        dead = [t for t, m in self._sessions.items()
                if not (_parse_iso(m.get("expires_utc")) or datetime.min.replace(tzinfo=timezone.utc)) > now]
        for t in dead:
            self._sessions.pop(t, None)


def _parse_iso(value) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


# --------------------------------------------------------------------------- #
# Login throttling (per IP, in-memory)
# --------------------------------------------------------------------------- #
class LoginThrottle:
    def __init__(self, max_attempts: int | None = None,
                 window_seconds: int | None = None):
        self._max = max_attempts or config.LOGIN_MAX_ATTEMPTS
        self._window = window_seconds or config.LOGIN_WINDOW_SECONDS
        self._lock = threading.Lock()
        self._attempts: dict[str, list[float]] = {}

    def check(self, ip: str) -> tuple[bool, int]:
        """Return (allowed, retry_after_seconds)."""
        now = time.monotonic()
        with self._lock:
            times = [t for t in self._attempts.get(ip, []) if now - t < self._window]
            self._attempts[ip] = times
            if len(times) >= self._max:
                retry = int(self._window - (now - times[0])) + 1
                return False, max(retry, 1)
            return True, 0

    def record_failure(self, ip: str) -> None:
        with self._lock:
            self._attempts.setdefault(ip, []).append(time.monotonic())

    def reset(self, ip: str) -> None:
        with self._lock:
            self._attempts.pop(ip, None)


def client_ip(request: Request) -> str:
    """Peer address used for login throttling and session audit.

    X-Forwarded-For is trusted only when the direct peer is a configured
    trusted proxy (``config.DASHBOARD_TRUSTED_PROXIES``). By default it is
    ignored: a spoofed XFF header must not be able to rotate the throttle
    key and bypass the login rate limit.
    """
    peer = request.client.host if request.client else "unknown"
    if config.DASHBOARD_TRUSTED_PROXIES and peer in config.DASHBOARD_TRUSTED_PROXIES:
        fwd = request.headers.get("x-forwarded-for", "")
        if fwd:
            return fwd.split(",")[0].strip()
    return peer


# --------------------------------------------------------------------------- #
# FastAPI dependency
# --------------------------------------------------------------------------- #
def require_session(request: Request) -> str:
    """Dependency: valid session cookie or 401."""
    store: SessionStore = request.app.state.sessions
    token = request.cookies.get(SESSION_COOKIE)
    if not store.validate(token):
        raise HTTPException(status_code=401, detail="authentication required")
    return token