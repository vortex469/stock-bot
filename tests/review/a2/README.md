# A2 reviewer regression set

Written by the reviewer (Claude Code) for the A2 review of a6191bb, separately
from `tests/test_citation_validator.py`. Labels follow contract §3.2 as amended
through A-2026-12-21-7, so mismatches are expected until the validator implements it.
Pytest does not collect these files. Each exits 0 only when clean:

```sh
.venv/bin/python tests/review/a2/heldout.py  # analyst prose on recorded packages
.venv/bin/python tests/review/a2/edge.py     # Unicode, units, signs, amendment cases
.venv/bin/python tests/review/a2/timing.py   # 100 KB pathological input, 1 s limit each
.venv/bin/python tests/review/a2/fuzz.py     # exceptions, purity, determinism
```

In `edge.py`, `FINDINGS` marks expectations from the review that the contract
does not state. `None` cases are undecided and never fail.
