#!/usr/bin/env python
"""StockLens database backup & recovery verification.

Backups use the SQLite online-backup API (safe against a running database)
for the portfolio and alerts stores, and plain copies for the JSON state
files. Every backup is verified before it is reported as good:

  * SQLite copies  -> PRAGMA integrity_check + row counts
  * JSON copies    -> json.load round-trip

Usage:
    .venv/bin/python scripts/backup_db.py            # backup into data/backups/<ts>/
    .venv/bin/python scripts/backup_db.py --keep 30  # prune to 30 most recent
    .venv/bin/python scripts/backup_db.py --restore <backup-dir> --into <dir>
                                                     # recovery drill: restore + verify

Exit code 0 = success, 1 = failure. Never touches the live databases
read-only except through the backup API.
"""
from __future__ import annotations

import argparse
import json
import shutil
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent
DATA_DIR = PROJECT / "data"
CONFIG_DIR = Path.home() / ".config" / "stock-analyst"

SQLITE_SOURCES = [DATA_DIR / "portfolio.db", DATA_DIR / "alerts.db"]
JSON_SOURCES = [
    DATA_DIR / "sessions.json",
    CONFIG_DIR / "dashboard.json",
]
BACKUP_ROOT = DATA_DIR / "backups"


def _backup_sqlite(src: Path, dst: Path) -> dict:
    """Online-backup src -> dst, then verify integrity + row counts."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    if not src.exists():
        return {"file": src.name, "status": "missing (skipped)"}
    con = sqlite3.connect(f"file:{src}?mode=ro", uri=True)
    try:
        out = sqlite3.connect(dst)
        try:
            con.backup(out)
        finally:
            out.close()
    finally:
        con.close()
    # Verify the copy
    chk = sqlite3.connect(dst)
    try:
        integrity = chk.execute("PRAGMA integrity_check").fetchone()[0]
        tables = [r[0] for r in chk.execute(
            "SELECT name FROM sqlite_master WHERE type='table' "
            "AND name NOT LIKE 'sqlite_%' ORDER BY name")]
        counts = {t: chk.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0]
                  for t in tables}
    finally:
        chk.close()
    ok = integrity == "ok"
    return {"file": src.name, "status": "ok" if ok else f"INTEGRITY FAIL: {integrity}",
            "tables": counts}


def _backup_json(src: Path, dst: Path) -> dict:
    dst.parent.mkdir(parents=True, exist_ok=True)
    if not src.exists():
        return {"file": src.name, "status": "missing (skipped)"}
    shutil.copy2(src, dst)
    try:
        json.loads(dst.read_text())
    except (json.JSONDecodeError, OSError) as exc:
        return {"file": src.name, "status": f"JSON FAIL: {exc}"}
    return {"file": src.name, "status": "ok"}


def run_backup(dest: Path, keep: int | None) -> int:
    results = []
    for src in SQLITE_SOURCES:
        results.append(_backup_sqlite(src, dest / "data" / src.name))
    for src in JSON_SOURCES:
        rel = ("config/" + src.name) if src.parent == CONFIG_DIR else ("data/" + src.name)
        results.append(_backup_json(src, dest / rel))
    # lock down the backup tree (sessions.json / dashboard.json are sensitive)
    for p in sorted(dest.rglob("*")):
        if p.is_file():
            p.chmod(0o600)
    dest.chmod(0o700)

    bad = [r for r in results if not r["status"].startswith(("ok", "missing"))]
    for r in results:
        extra = ""
        if r.get("tables"):
            extra = " rows=" + json.dumps(r["tables"])
        print(f"  {r['file']}: {r['status']}{extra}")
    if keep is not None:
        _prune(keep)
    print(f"backup -> {dest}")
    return 1 if bad else 0


def _prune(keep: int) -> None:
    dirs = sorted([d for d in BACKUP_ROOT.iterdir() if d.is_dir()],
                  key=lambda d: d.name, reverse=True)
    for old in dirs[keep:]:
        shutil.rmtree(old)
        print(f"  pruned old backup: {old.name}")


def run_restore(backup_dir: Path, into: Path) -> int:
    """Recovery drill: copy backup contents into `into` and verify readability."""
    ok = True
    for db in sorted((backup_dir / "data").glob("*.db")):
        target = into / "data" / db.name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(db, target)
        chk = sqlite3.connect(target)
        try:
            integrity = chk.execute("PRAGMA integrity_check").fetchone()[0]
            tables = [r[0] for r in chk.execute(
                "SELECT name FROM sqlite_master WHERE type='table' "
                "AND name NOT LIKE 'sqlite_%'")]
            counts = {t: chk.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0]
                      for t in tables}
        finally:
            chk.close()
        good = integrity == "ok"
        ok &= good
        print(f"  restored {db.name}: integrity={integrity} rows={json.dumps(counts)}")
    for j in sorted(backup_dir.rglob("*.json")):
        target = into / j.relative_to(backup_dir)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(j, target)
        try:
            json.loads(target.read_text())
            print(f"  restored {j.relative_to(backup_dir)}: json ok")
        except (json.JSONDecodeError, OSError) as exc:
            ok = False
            print(f"  restored {j.relative_to(backup_dir)}: JSON FAIL: {exc}")
    print("RECOVERY DRILL:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--dest", type=Path, default=None,
                    help="backup directory (default: data/backups/<UTC timestamp>)")
    ap.add_argument("--keep", type=int, default=None,
                    help="keep only the N most recent backups in data/backups")
    ap.add_argument("--restore", type=Path, default=None,
                    help="recovery drill: restore this backup directory")
    ap.add_argument("--into", type=Path, default=None,
                    help="restore target directory (default: <restore-dir>-restored)")
    args = ap.parse_args()

    if args.restore:
        into = args.into or Path(str(args.restore) + "-restored")
        return run_restore(args.restore, into)

    dest = args.dest or (BACKUP_ROOT /
                         datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S"))
    print(f"backing up to {dest}")
    return run_backup(dest, args.keep)


if __name__ == "__main__":
    sys.exit(main())