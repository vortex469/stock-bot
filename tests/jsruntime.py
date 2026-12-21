"""The JS runtime the dashboard tests execute app.js / sw.js in.

Resolution: $STOCKLENS_NODE, else `node` on PATH. A test that needs it is
marked ``@pytest.mark.needs_node``; conftest FAILS (never skips) such a test
when no runtime resolves, so a missing dependency cannot pass a gate quietly.
"""
from __future__ import annotations

import os
import shutil


def node() -> str | None:
    """Path to a runnable node, or None. A STOCKLENS_NODE that is set but not
    an executable file resolves to None (it is never silently replaced by PATH)."""
    env = os.environ.get("STOCKLENS_NODE")
    if env:
        return env if os.path.isfile(env) and os.access(env, os.X_OK) else None
    return shutil.which("node")


def missing_reason() -> str:
    env = os.environ.get("STOCKLENS_NODE")
    if env:
        return f"STOCKLENS_NODE={env} is not an executable file"
    return "no JS runtime: set STOCKLENS_NODE (or put node on PATH); scripts/run-gates.sh sets it"
