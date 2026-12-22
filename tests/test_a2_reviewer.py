"""Run the unmodified A2 reviewer programs in the offline suite."""
import subprocess
import sys
from pathlib import Path

import pytest


@pytest.mark.parametrize('script', ['heldout.py', 'fresh.py', 'edge.py', 'timing.py', 'fuzz.py'])
def test_a2_reviewer(script):
    # Isolate argv, the timing alarm and the fuzz script's hash-seed child.
    path = Path(__file__).resolve().parent / 'review' / 'a2' / script
    result = subprocess.run([sys.executable, str(path)], capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stdout + result.stderr
