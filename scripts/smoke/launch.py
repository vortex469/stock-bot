"""Isolated StockLens server for the v0.5 release smoke: every config path -> a temp dir.

Usage (from the repo root):
    export SMOKE_DIR=$(mktemp -d)
    python scripts/smoke/launch.py &      # writes $SMOKE_DIR/pw.txt (throwaway password)
    python scripts/smoke/smoke.py         # runs against 127.0.0.1:8731
Never touches the real data dir, credentials or dashboard config.
"""
import os, pathlib, secrets, sys, tempfile
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2]))
root = pathlib.Path(tempfile.mkdtemp(prefix="sl-smoke-", dir=os.environ["SMOKE_DIR"]))
os.environ["STOCKLENS_CREDENTIALS"] = str(root / "credentials.json")
os.environ["STOCKLENS_DASHBOARD_CONFIG"] = str(root / "dashboard.json")
from stocklens import config
for name in ("DATA_DIR", "CHART_DIR", "REPORT_DIR"):
    p = root / name.lower(); p.mkdir(); setattr(config, name, p)
config.CREDENTIALS_FILE = root / "credentials.json"
config.DASHBOARD_CONFIG_FILE = root / "dashboard.json"
config.DASHBOARD_PORT = 8731
from stocklens.web import auth
from stocklens.web.app import create_app
pw = secrets.token_urlsafe(16)
auth.set_password(pw)
(pathlib.Path(os.environ["SMOKE_DIR"]) / "pw.txt").write_text(pw)
(pathlib.Path(os.environ["SMOKE_DIR"]) / "root.txt").write_text(str(root))
import uvicorn
uvicorn.run(create_app(), host="127.0.0.1", port=8731, log_level="warning")
