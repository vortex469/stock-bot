"""Run the unmodified A2 reviewer programs in the offline suite."""
import subprocess
import sys
from pathlib import Path

import pytest


@pytest.mark.parametrize('script', [
    'placeholder.py', 'a9/heldout.py', 'a9/fresh.py', 'a9/edge.py',
    'a9/timing.py', 'a9/fuzz.py', 'a9/oracle.py',
    'a11.py', 'values.py', 'a12.py',
])
def test_a2_reviewer(script):
    # Isolate argv, the timing alarm and the fuzz script's hash-seed child.
    path = Path(__file__).resolve().parent / 'review' / 'a2' / script
    result = subprocess.run([sys.executable, str(path)], capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stdout + result.stderr
