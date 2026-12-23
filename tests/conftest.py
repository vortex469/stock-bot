"""Test isolation: no test may touch real data, config or the live service.

1. At session start every stocklens path (data/, charts/, reports/,
   ~/.config/stock-analyst/credentials.json and dashboard.json, the Hermes
   key file) is redirected into a throwaway session directory. Each test
   then gets its own fresh copy under ``tmp_path`` (tests in
   tests/acceptance share the session directory, since their packages and
   logged-in client are session-scoped).
2. A ``sys.addaudithook`` guard is active during every test's setup, call
   and teardown. Opening, connecting to (SQLite), creating, renaming,
   deleting or listing anything under the real locations raises
   PermissionError at the call site, and the test fails at teardown even
   when the code under test swallowed that error. Connecting to the live
   dashboard port is blocked the same way.

The SEC ticker->CIK cache is public SEC data: it is copied once into the
session directory (before any test runs) so network tests do not refetch it.
Set STOCKLENS_TEST_GUARD=0 to disable the guard while debugging (never in CI).
"""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
from pathlib import Path

import pytest

from stocklens import config, schwab, schwab_data, sec
from stocklens.web import analyst

# -- the real locations, captured before anything is redirected -------------- #
_HOME = Path.home()
REAL_ROOTS = tuple(str(p.resolve()) for p in (
    config.DATA_DIR,
    config.CHART_DIR,
    config.REPORT_DIR,
    config.PROJECT_DIR / "data",      # even if STOCKLENS_*_DIR is exported
    config.PROJECT_DIR / "charts",
    config.PROJECT_DIR / "reports",
    _HOME / ".config" / "stock-analyst",
    _HOME / ".hermes",
    Path(config.CREDENTIALS_FILE).parent,
    Path(config.DASHBOARD_CONFIG_FILE).parent,
))
LIVE_PORTS = frozenset({8730, int(config.DASHBOARD_PORT)})
_REAL_TICKER_CACHE = Path(sec.TICKER_CACHE)

# (attribute on module, file/dir name inside the isolated root, is_dir)
_CONFIG_PATHS = (
    ("DATA_DIR", "data", True),
    ("CHART_DIR", "charts", True),
    ("REPORT_DIR", "reports", True),
    ("PORTFOLIO_DB", "data/portfolio.db", False),
    ("ALERTS_DB", "data/alerts.db", False),
    ("MONITOR_CONFIG_FILE", "data/monitor.json", False),
    ("CREDENTIALS_FILE", "config/credentials.json", False),
    ("DASHBOARD_CONFIG_FILE", "config/dashboard.json", False),
)
_ENV = {  # for any subprocess a test starts
    "STOCKLENS_CREDENTIALS": "config/credentials.json",
    "STOCKLENS_DASHBOARD_CONFIG": "config/dashboard.json",
    "STOCKLENS_SCHWAB_DIR": "config",       # read at each use, never the owner's login
}


def _layout(root: Path) -> dict:
    for sub in ("data", "charts", "reports", "config"):
        (root / sub).mkdir(parents=True, exist_ok=True)
    return {attr: root / rel for attr, rel, _ in _CONFIG_PATHS}


def _is_real(path) -> str | None:
    if isinstance(path, int) or path is None:
        return None
    try:
        p = os.path.abspath(os.fsdecode(path))
    except Exception:
        return None
    for r in REAL_ROOTS:
        if p == r or p.startswith(r + os.sep):
            return p
    return None


# -- the guard ----------------------------------------------------------------- #
_guard = {"active": False, "violations": []}
_PATH_EVENTS = {"open", "sqlite3.connect", "os.mkdir", "os.remove", "os.rename",
                "os.rmdir", "os.chmod", "os.utime", "os.truncate", "os.listdir",
                "os.scandir", "shutil.copyfile", "shutil.rmtree"}


def _audit(event, args):
    if not _guard["active"]:
        return
    if event in _PATH_EVENTS and args:
        hit = _is_real(args[0])
        if not hit and event in ("os.rename", "shutil.copyfile") and len(args) > 1:
            hit = _is_real(args[1])
        if hit:
            _guard["violations"].append(f"{event}: {hit}")
            raise PermissionError(f"test isolation: {event} on real path {hit}")
    elif event == "socket.connect" and len(args) > 1:
        addr = args[1]
        if isinstance(addr, tuple) and len(addr) >= 2 and addr[1] in LIVE_PORTS:
            _guard["violations"].append(f"socket.connect: {addr[0]}:{addr[1]}")
            raise PermissionError(f"test isolation: connection to live dashboard port {addr[1]}")


def _session_setup():
    root = Path(tempfile.mkdtemp(prefix="stocklens-tests-"))
    paths = _layout(root)
    for attr, value in paths.items():
        setattr(config, attr, value)
    for var, rel in _ENV.items():
        os.environ[var] = str(root / rel)
    # public SEC ticker map: seed once so live tests need not refetch it
    seeded = root / "data" / _REAL_TICKER_CACHE.name
    if _REAL_TICKER_CACHE.exists():
        shutil.copy2(_REAL_TICKER_CACHE, seeded)
    sec.TICKER_CACHE = seeded
    analyst.DEFAULT_KEY_FILE = str(root / "config" / "hermes.env")
    return root


def _no_schwab(*_args, **_kwargs):
    raise AssertionError("a test tried to contact Schwab: use a fake transport")


SESSION_ROOT = _session_setup()
schwab.transport = _no_schwab
if os.environ.get("STOCKLENS_TEST_GUARD", "1") != "0":
    sys.addaudithook(_audit)


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_protocol(item, nextitem):
    _guard["violations"] = []
    _guard["active"] = os.environ.get("STOCKLENS_TEST_GUARD", "1") != "0"
    try:
        yield
    finally:
        _guard["active"] = False


def pytest_runtest_setup(item):
    """A test marked needs_node FAILS when no JS runtime resolves: a missing
    dependency must never turn a gate green by skipping (tests/jsruntime.py)."""
    if item.get_closest_marker("needs_node"):
        import jsruntime
        if not jsruntime.node():
            pytest.fail(f"MISSING DEPENDENCY: {jsruntime.missing_reason()}", pytrace=False)


@pytest.fixture(autouse=True)
def _isolated_paths(request, tmp_path_factory, monkeypatch):
    """Fresh data/config locations per test, then fail on any real access."""
    if "tests/acceptance" not in str(request.node.fspath).replace("\\", "/"):
        root = tmp_path_factory.mktemp("stocklens")
        for attr, value in _layout(root).items():
            monkeypatch.setattr(config, attr, value)
        for var, rel in _ENV.items():
            monkeypatch.setenv(var, str(root / rel))
        cache = root / "data" / _REAL_TICKER_CACHE.name
        seeded = SESSION_ROOT / "data" / _REAL_TICKER_CACHE.name
        if seeded.exists():
            shutil.copy2(seeded, cache)
        monkeypatch.setattr(sec, "TICKER_CACHE", cache)
        monkeypatch.setattr(analyst, "DEFAULT_KEY_FILE", str(root / "config" / "hermes.env"))
        schwab_data.clear_cache()
    yield
    if _guard["violations"]:
        seen = list(dict.fromkeys(_guard["violations"]))
        pytest.fail("test touched real data/config or the live service:\n  " + "\n  ".join(seen),
                    pytrace=False)
