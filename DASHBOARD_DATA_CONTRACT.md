# Dashboard data contract

The public website is a read-only presentation layer. It must not run scanners, call brokers, or modify trading decisions.

## Independent namespaces

- `data/nse-v8/latest.json`: latest NSE V8 publication.
- `data/ecms/latest.json`: latest ECMS publication.
- Each dataset may include its own `history` array.
- Never merge NSE V8 and ECMS CSVs, caches, scanner statuses, or run histories.

## Required envelope

```json
{
  "schema_version": "1.0",
  "system": "NSE_V8",
  "generated_at_utc": "ISO-8601",
  "run": {
    "id": "GitHub run ID",
    "run_number": 0,
    "event": "schedule",
    "mode": "EOD",
    "conclusion": "success",
    "started_at": "ISO-8601",
    "completed_at": "ISO-8601",
    "url": "GitHub Actions run URL"
  },
  "data_status": {
    "status": "AVAILABLE",
    "scanner_status": "SUCCESS",
    "as_of_date": "YYYY-MM-DD",
    "last_success_at": "ISO-8601",
    "source": "validated workflow artifact",
    "message": "",
    "warnings": []
  },
  "summary": {},
  "tables": {},
  "files": [],
  "history": []
}
```

## Status semantics

- Workflow conclusion and scanner status are separate fields.
- `AVAILABLE`: current run has validated report data.
- `STALE`: current run did not produce a valid scan; previous successful data remains visible with its original timestamp.
- `UNAVAILABLE`: no successful data has ever been published.
- `FAILED` / `SKIPPED` are scanner states, not successful data states.
- Do not create synthetic stock rows or infer PASS values when a source file is absent.

## NSE V8 tables

- `watchlist`: rows from `outputs/v8_eod_watchlist.csv`.
- `signal_history`: allowlisted rows from durable `data/signal_history/signal_log.csv`.
- `signal_outcomes`: allowlisted rows from durable `data/signal_history/signal_outcomes.csv`, joined to the signal date/symbol context (V8 status, score, setup and delivery category).
- Additional validated output tables may be included by the publisher with their source filename preserved.
- Durable signal history is sourced from `data/signal_history/signal_log.csv` and `signal_outcomes.csv`, not from ECMS.

## ECMS tables

- `eod_research`: `outputs/ecms/volume_gainers_eod_research.csv`.
- `eod_page`: `outputs/ecms/volume_gainers_eod_nse_page.csv`.
- `morning_research`: `outputs/ecms/volume_gainers_morning_recheck.csv`.
- `morning_page`: `outputs/ecms/volume_gainers_morning_nse_page.csv`.
- `manual_research` / `manual_page`: manual-observation outputs, when present.
- Execution state comes from `outputs/ecms/ecms_execution_status.json`.
- Do not use fundamental workspace/cache CSVs as the stock research table unless the publisher validates and explicitly attaches their provenance.
- Signal outcomes are retrospective observations across logged candidates, including SKIP rows; they are not a strategy win rate, broker P&L or backtest.

## Privacy and integrity

- Never publish secrets, tokens, account risk configuration, broker data, or account-derived position sizing.
- Preserve source filenames, as-of date, run ID, scanner status, and warnings.
- Publish only validated report artifacts after existing redaction steps.
- A skipped or failed run must not overwrite the last successful stock dataset with an empty table.
