# A-9 trial: typed figures vs placeholders

Reviewer's trial (Claude Code, 2026-12-22) behind amendment A-2026-12-21-9.
Two formats on the LAN model `qwen4-35b-a3b-ultra`, reasoning off, two
requests at a time, recorded public packages only: AAPL, LUNR, SCHD, YMAX,
5 reports each per format and trial (80 reports, 139 calls).

- **typed**: the LLM types each figure and cites it, `$12.3 billion [f:path]`.
- **placeholder**: the LLM writes `{f:path}`; code renders the value.

Trial 2 repeats trial 1 with prompt fixes for both formats, written after
seeing trial 1, so it is a best case.

## Results

| Passed, of 20 | Trial 1 first try | Trial 1 after retry | Trial 2 first try | Trial 2 after retry |
|---|---|---|---|---|
| Typed | 0 | 6 | 0 | 8 |
| Placeholder | 6 | 18 | 15 | 18 |

- **Typed rejections** are mostly citation placement. If a citation may come
  later in the clause, 15 of 20 pass after the retry in both trials
  (`rescore.py`); allowing scores in brackets as well gives 19 in trial 2
  (one-off check, script not kept).
- **Placeholder rejections**, final: trial 1, two LUNR reports without the
  `f:`; trial 2, two LUNR reports hit by a checker error on "from a profit of
  … to a loss of …". A-9 fixes the rule; **the fix is not tested here**.
- **Speed:** 6 of 139 calls took longer than 180 s, max 239 s.
- **False statements** (reviewer's reading, not a script): 11 of the 36
  accepted placeholder reports and 2 of the 14 accepted typed ones. All 10
  SCHD placeholder reports tie the 2022–2025 growth rate to 2022–2026; one of
  them also gives 4.57% where the source says 90%; one LUNR report calls a
  larger loss an improvement. The two rates are not comparable: no typed AAPL
  report was accepted.
- **116 probes** written against the typed-value validator, 53 of which pass
  it: 110 are caught in placeholder form, 5 become correct text, 1 passed
  (money in brackets; A-9 rejects it).
- **54 further probes:** every figure is rendered correctly, but 38 false or
  vague sentences pass.
- **Not trialled:** Q&A.

## Files

| File | Content |
|---|---|
| `lib.py` | prototype renderer and checker, unchanged during both trials |
| `run.py`, `run2.py` | prompts and runner for trial 1 and 2 (these call the LAN model) |
| `trial.jsonl`, `trial2.jsonl`, `*.log` | all reports with problems, seconds and tokens; run logs |
| `analyse.py`, `rescore.py` | tables above; argument `trial.jsonl` (default) or `trial2.jsonl` |
| `show.py` | accepted reports as rendered: `show.py placeholder AAPL,SCHD [trial.jsonl]` |
| `probes_typed.py`, `probes.py`, `unseen.py` | the 116 probes, their placeholder form, the 54 further ones |
| `selftest.py` | renderer against the typed-value validator on all 5,732 numeric fields |
| `speed.py` | latency check (calls the LAN model) |

Only file paths were changed when the scripts were copied here, and a
comparison with an older validator was dropped from `probes_typed.py`.

This is a record, not product code. It uses internals of
`stocklens/citations.py` at `0761cb0` and stops working once A2 replaces
them; run it from a checkout of that commit. The probes that still apply are
in `tests/review/a2/placeholder.py`. The prototype differs from the approved
text there: it accepts `({f:money})`, `(SEK): {f:…}` and `up a fifth`, rejects
`T-bills` after a figure and the profit-to-loss sentence, and shows no `+` on
change measures.
