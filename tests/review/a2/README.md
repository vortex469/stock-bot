# A2 reviewer regression set

Written by the reviewer (Claude Code), separately from the builder's tests. Labels follow contract §3.2 as
amended through A-2026-12-22-12. Pytest does not collect these files directly; `tests/test_a2_reviewer.py` runs
the scripts it lists as part of gate 1. Each exits 0 only when clean.

In gate 1 now:

```sh
.venv/bin/python tests/review/a2/placeholder.py  # adversarial probes for A-9
.venv/bin/python tests/review/a2/a9/heldout.py   # analyst prose on recorded packages
.venv/bin/python tests/review/a2/a9/fresh.py     # second held-out set, mostly wrong
.venv/bin/python tests/review/a2/a9/edge.py      # Unicode, units, signs, lists
.venv/bin/python tests/review/a2/a9/timing.py    # check() plus render(), 100 KB, 1 s limit each
.venv/bin/python tests/review/a2/a9/fuzz.py      # exceptions, purity, determinism, no typed figure accepted
.venv/bin/python tests/review/a2/a9/oracle.py    # exact text of every numeric and date field
.venv/bin/python tests/review/a2/a11.py          # A-11 probes and the 20 second-trial reports
.venv/bin/python tests/review/a2/values.py       # 200,000 random values against the oracle
```

Added by the review of `595b393`, not in gate 1 yet:

```sh
.venv/bin/python tests/review/a2/a12.py          # A-12 examples, must-reject and must-pass
```

- **For the builder:** `a12.py` has 101 mismatches at `595b393` and must pass once A-12 is implemented. In the
  same commit, add it to the list in `tests/test_a2_reviewer.py`; the nine others stay.
  Do not edit the labels or `a9/expected/`; if one looks wrong, stop and ask the reviewer.
- **Interface:** `check()` and `render()` as described in `a9/common.py`.
- **New gaps** go to `docs/reviews/v0.6-gate8-log.md`, not here, unless one appears in a really generated report.
- **Unscored cases** (`LIMIT`, `OPEN`) are printed but never fail: the contract does not decide them, or lists
  them as known limits. Only expectations stated in the contract are scored.
- **Oracle:** computed from the raw JSON without `package_fields` or the renderer. The format is §3.2 point 2.
  `a9/HANDCHECK.md` lists the values compared with the dashboard.
- **Typed wrong numbers** (wrong sign, scale, magnitude, rounding) cannot be written with a placeholder.
  Those old cases now check that the true value is rendered. Wrong metric names are known limits
  (§3.2 point 10).
- `a9/intel.json` is the portfolio payload built from the test fixture, not from a real ledger.

The five typed-value scripts for the validator that A-2026-12-21-9 replaced were deleted in `531c6cb`; they are
in git at `77afacb`.
