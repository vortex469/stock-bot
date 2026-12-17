# Scheduled market reports via Hermes cron

The engine is cron-friendly by design:

- `report` prints markdown to stdout and saves a copy under `reports/`.
- `alert check` exits **3** when any alert fired this run (0 = nothing),
  so a cron tick can react only when something happened.

## Create the jobs (from a Hermes session)

Ask Hermes to do this, or run it yourself with the `cronjob_manage` tool.
Two useful jobs:

### 1. Daily market report

```
cronjob(action="create",
  schedule="30 13 * * 1-5",            # 13:30 UTC ≈ 9:30 ET open, weekdays
  prompt="Load the stock-analyst skill and run: ~/stock-analyst/.venv/bin/python -m stocklens report --symbols <YOUR TICKERS>. Send me the markdown report. If it fails, tell me the error — do not retry more than once.",
  deliver=<your destination>)
```

### 2. Alert sweep

```
cronjob(action="create",
  schedule="*/30 * * * 1-5",           # every 30 min during market hours
  prompt="Load the stock-analyst skill and run: ~/stock-analyst/.venv/bin/python -m stocklens alert check. Exit code 3 means alerts fired — send me those alerts with price, threshold and timestamp. Exit 0: stay silent.",
  deliver=<your destination>)
```

Adjust `schedule` to your timezone/market (US equities: 13:30–20:00 UTC in
winter, 13:30–20:00 UTC EDT window roughly 13:30–19:00/20:00 UTC year-round
depending on DST — pick offsets you care about).

## Managing alerts

```bash
VENV=~/stock-analyst/.venv/bin/python
$VENV -m stocklens alert add --symbol LUNR --condition price_below --threshold 8 --note "add more"
$VENV -m stocklens alert add --symbol SCHD --condition rsi_below --threshold 35
$VENV -m stocklens alert list
$VENV -m stocklens alert history
$VENV -m stocklens alert remove --id 2
```

Conditions: `price_above`, `price_below`, `change_pct_above`,
`change_pct_below`, `rsi_above`, `rsi_below`, `volume_above` (relative
volume vs 20-day average). A fired alert won't re-fire for 12 hours
(cooldown) and every trigger is logged in `alert_events`.

## Report contents

Quote snapshot (yahoo + finnhub when configured), technical summary with
bar timestamps, recent candlestick patterns, support/resistance levels,
news headlines, next earnings date, portfolio table with live prices,
active alerts + recent triggers, and a data-sources/caveats footer.
Reports are saved to `~/stock-analyst/reports/report_<timestamp>.md`.