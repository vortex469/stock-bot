"""Isolated StockLens server for the v0.5 release smoke: every config path -> a temp dir.

Usage (from the repo root):
    export SMOKE_DIR=$(mktemp -d)
    python scripts/smoke/launch.py &      # writes $SMOKE_DIR/pw.txt (throwaway password)
    python scripts/smoke/smoke.py         # runs against 127.0.0.1:8731

Never touches the real data dir, credentials, dashboard config or Hermes env.
Isolation mirrors tests/conftest.py: every derived path in ``config`` is
redirected (not just DATA_DIR — PORTFOLIO_DB etc. are computed at import
time), and an audit hook refuses any file access under the real roots, so
a path this list misses fails loudly instead of writing real data.
"""
import os
import pathlib
import secrets
import shutil
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2]))
smoke_dir = pathlib.Path(os.environ["SMOKE_DIR"])
root = pathlib.Path(tempfile.mkdtemp(prefix="sl-smoke-", dir=smoke_dir))
for sub in ("data", "charts", "reports", "config"):
    (root / sub).mkdir()
os.environ["STOCKLENS_DATA_DIR"] = str(root / "data")       # honoured since 2026-12-20
os.environ["STOCKLENS_CHART_DIR"] = str(root / "charts")
os.environ["STOCKLENS_REPORT_DIR"] = str(root / "reports")
os.environ["STOCKLENS_CREDENTIALS"] = str(root / "config/credentials.json")
os.environ["STOCKLENS_DASHBOARD_CONFIG"] = str(root / "config/dashboard.json")
os.environ["STOCKLENS_SCHWAB_DIR"] = str(root / "config")     # never the owner's Schwab login

from stocklens import config, sec  # noqa: E402
from stocklens.web import analyst  # noqa: E402

REAL_ROOTS = tuple(os.path.abspath(p) for p in (
    config.PROJECT_DIR / "data", config.PROJECT_DIR / "charts", config.PROJECT_DIR / "reports",
    pathlib.Path.home() / ".config" / "stock-analyst",   # real credentials + dashboard.json
    pathlib.Path.home() / ".hermes",
))
real_ticker_cache = pathlib.Path(sec.TICKER_CACHE)

# same table as tests/conftest.py::_CONFIG_PATHS
for attr, rel in (("DATA_DIR", "data"), ("CHART_DIR", "charts"), ("REPORT_DIR", "reports"),
                  ("PORTFOLIO_DB", "data/portfolio.db"), ("ALERTS_DB", "data/alerts.db"),
                  ("MONITOR_CONFIG_FILE", "data/monitor.json"),
                  ("CREDENTIALS_FILE", "config/credentials.json"),
                  ("DASHBOARD_CONFIG_FILE", "config/dashboard.json")):
    setattr(config, attr, root / rel)
if real_ticker_cache.exists():          # public SEC ticker map; copy, don't share
    shutil.copy2(real_ticker_cache, root / "data" / real_ticker_cache.name)
sec.TICKER_CACHE = root / "data" / real_ticker_cache.name
analyst.DEFAULT_KEY_FILE = str(root / "config" / "hermes.env")
config.DASHBOARD_PORT = 8731

# any remaining reference to a real location must fail, not write
for attr in (a for a in dir(config) if not a.startswith("_")):
    v = getattr(config, attr)
    if isinstance(v, (str, pathlib.Path)) and os.path.isabs(str(v)) and \
            any(os.path.abspath(v) == r or os.path.abspath(v).startswith(r + os.sep) for r in REAL_ROOTS):
        sys.exit(f"smoke isolation: config.{attr} still points at {v}")

_EVENTS = {"open", "sqlite3.connect", "os.mkdir", "os.remove", "os.rename", "os.rmdir",
           "os.chmod", "os.utime", "os.truncate", "shutil.copyfile", "shutil.rmtree"}


def _guard(event, args):
    if event in _EVENTS and args and isinstance(args[0], (str, bytes, os.PathLike)):
        p = os.path.abspath(os.fsdecode(args[0]))
        if any(p == r or p.startswith(r + os.sep) for r in REAL_ROOTS):
            raise PermissionError(f"smoke isolation: {event} on real path {p}")


sys.addaudithook(_guard)

from stocklens.web import auth  # noqa: E402
from stocklens.web.app import create_app  # noqa: E402

pw = secrets.token_urlsafe(16)
auth.set_password(pw)
(smoke_dir / "pw.txt").write_text(pw)
(smoke_dir / "root.txt").write_text(str(root))
import uvicorn  # noqa: E402

uvicorn.run(create_app(), host="127.0.0.1", port=8731, log_level="warning")
