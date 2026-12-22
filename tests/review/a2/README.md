# A2 reviewer regression set

Written by the reviewer (Claude Code) for the A2 reviews of a6191bb and 1790b1b, separately
from `tests/test_citation_validator.py`. Labels follow contract §3.2 as amended
through A-2026-12-21-8, so mismatches are expected until the validator implements it.
Pytest does not collect these files directly; `tests/test_a2_reviewer.py` runs
the scripts it lists as part of gate 1. Each exits 0 only when clean:

```sh
.venv/bin/python tests/review/a2/heldout.py  # analyst prose on recorded packages
.venv/bin/python tests/review/a2/fresh.py    # second held-out set, mostly wrong numbers
.venv/bin/python tests/review/a2/edge.py     # Unicode, units, signs, amendment cases
.venv/bin/python tests/review/a2/timing.py   # 100 KB pathological input, 1 s limit each
.venv/bin/python tests/review/a2/fuzz.py     # exceptions, purity, determinism
```

In `edge.py`, `None` cases are not decided by the contract; they are printed
but never fail. Only expectations stated in the contract are scored.
