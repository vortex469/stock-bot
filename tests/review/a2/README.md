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

The five scripts above test the typed-value validator, which A-2026-12-21-9 replaces.
They stay in gate 1 only until the reopened A2 lands.

## Placeholder set (A-2026-12-21-9)

Written by the reviewer before A2 was built; labels follow §3.2 as amended by A-9.

```sh
.venv/bin/python tests/review/a2/placeholder.py  # adversarial probes
.venv/bin/python tests/review/a2/a9/heldout.py   # heldout.py converted
.venv/bin/python tests/review/a2/a9/fresh.py     # fresh.py converted
.venv/bin/python tests/review/a2/a9/edge.py      # edge.py converted, with A-9 cases
.venv/bin/python tests/review/a2/a9/timing.py    # check() plus render(), 100 KB, 1 s limit each
.venv/bin/python tests/review/a2/a9/fuzz.py      # exceptions, purity, determinism, no typed figure accepted
.venv/bin/python tests/review/a2/a9/oracle.py    # exact text of every numeric and date field
```

- **Interface:** `check()` and `render()` as described in `a9/common.py`. Until both exist the
  scripts exit 2, so gate 1 does not run them.
- **For the builder:** when A2 lands, replace the five old names in `tests/test_a2_reviewer.py` with
  these seven and delete the old five. Do not edit the labels or `a9/expected/`; if one looks
  wrong, stop and ask the reviewer.
- **Oracle:** computed from the raw JSON without `package_fields` or the renderer. The format is in the
  `a9/oracle.py` docstring; the decimals, the `x` suffix and the rounding are the reviewer's choice, because
  §3.2 leaves them open. `a9/HANDCHECK.md` lists the values compared with the dashboard.
- **Typed wrong numbers** (wrong sign, scale, magnitude, rounding) cannot be written with a placeholder.
  Those old cases now check that the true value is rendered. Wrong metric names are known limits
  (§3.2 point 10): printed, never scored.
- `a9/intel.json` is the portfolio payload built from the test fixture, not from a real ledger.

In the old `edge.py`, `None` cases are not decided by the contract; they are printed
but never fail. Only expectations stated in the contract are scored.
