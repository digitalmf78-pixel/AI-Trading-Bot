#!/usr/bin/env python3
"""Build isolated, privacy-filtered NSE V8 / ECMS dashboard datasets."""
from __future__ import annotations
import argparse
import csv
import json
import shutil
from datetime import datetime, timezone
from pathlib import Path

SCHEMA_VERSION = "1.0"
MAX_HISTORY = 200
MAX_ROWS = 10000

NSE_COLUMNS = [
    "TckrSymb", "EODWatchlistStatus", "EODWatchlistReason",
    "DeliveryCategory", "DeliveryFilterStatus", "DeliveryAConsecutivePassCount30D",
    "DeliveryBCount30DDisplay", "Delivery5DCategoryAStatus", "Delivery5DCategoryBStatus",
    "LiquidityTier", "LiquidityStatus", "LiquidityFilterStatus", "RVOL", "RVOLStatus",
    "SetupType", "TrendClassification", "RelativeStrengthNifty", "RSNiftyClassification",
    "V8Score", "V8ScoreCoveragePct", "SectorStrengthStatus", "MarketRegimeStatus",
    "FundamentalStatus", "FundamentalAssessmentStatus", "FundamentalReason",
    "FundamentalAsOfDate", "FundamentalSource", "PublicationDateStatus",
    "MetricPeriodAlignmentStatus", "FundamentalMetricsCompletenessPct",
    "RevenueGrowthPct", "ProfitGrowthPct", "ROEPercent", "ROCEPercent",
    "DebtToEquity", "InterestCoverage", "OperatingCashFlowINR", "FreeCashFlowINR",
    "RSI14", "EMA20", "EMA44", "EMA44Trend", "EMA44Position",
    "SRSupport", "SRResistance", "EntryZoneLow", "EntryZoneHigh",
    "StopLossPlan", "TargetPricePlan", "RiskReward", "RiskRewardStatus",
    "ChaseStatus", "RiskControlStatus", "ClsPric", "AsOfDate", "EODDate",
]
ECMS_COLUMNS = [
    "TckrSymb", "CompanyName", "EODResearchStatus", "FundamentalShortlistStatus",
    "FundamentalDecisionRole", "ResearchContinuationStatus", "FundamentalMetricsCoverageStatus",
    "FundamentalMetricPeriod", "FundamentalMetricBasis", "FundamentalMetricsPopulatedCount",
    "FundamentalMetricsMissingCount", "FundamentalMetricsOfficiallyVerifiedCount",
    "FundamentalMetricsMismatchCount", "FundamentalMetricsReconciliationRequiredCount",
    "FundamentalMetricsFilingMetadataNotConfirmedCount", "FundamentalMetricsMissingNames",
    "FundamentalVerificationStatus", "FundamentalStatus", "FundamentalSource",
    "FinancialPeriodEnd", "RevenueGrowthPct", "ProfitGrowthPct", "ROEPercent",
    "ROCEPercent", "DebtToEquity", "InterestCoverage", "OperatingCashFlowINR",
    "FreeCashFlowINR", "AvgVolume20D", "RVOL", "RVOLDataStatus", "EODDate",
    "PageVolume", "LTP", "ChangePct", "AvgVolume1W", "VolumeChangePct1W",
    "AvgVolume2W", "VolumeChangePct2W", "VolumeChangeTimes1W", "VolumeChangeTimes2W",
    "PageVolumeDataStatus", "PageVolumeSourceField", "NewsResearchStatus",
    "UpcomingEventsResearchStatus", "BulkBlockDealsResearchStatus",
    "CorporateActionResearchStatus", "MorningStatus", "ConfirmationStatus",
    "FundamentalConfirmationStatus", "PagePresenceDoubleConfirmed", "EODPageVolume",
    "EODPageVolumeDataStatus", "EODAvgVolume1W", "EODVolumeChangePct1W",
    "EODAvgVolume2W", "EODVolumeChangePct2W", "MorningPageVolume",
    "MorningAvgVolume1W", "MorningVolumeChangePct1W", "MorningAvgVolume2W",
    "MorningVolumeChangePct2W", "EODLTP", "MorningLTP", "EODRVOL", "MorningRVOL",
    "MorningRVOLDataStatus", "MorningFundamentalMetricsPopulatedCount",
    "MorningFundamentalMetricsMissingCount", "MorningFundamentalMetricsOfficiallyVerifiedCount",
    "MorningFundamentalMetricsMismatchCount", "MorningFundamentalNotForwardedReason",
    "MorningFundamentalDecisionRole", "MorningResearchContinuationStatus",
    "MorningFundamentalGateStatus", "MorningStrongFundamentalStatus",
    "MorningChangePct", "MorningVolumeChangeTimes1W", "MorningVolumeChangeTimes2W",
    "MorningPageVolumeDataStatus", "EODFundamentalShortlistStatus",
    "EODStrongFundamentalStatus", "MorningFundamentalStatus",
    "MorningFundamentalShortlistStatus", "DataQuality",
]

def load_json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}

def find_file(root: Path, filename: str):
    matches = sorted(root.rglob(filename)) if root.exists() else []
    return matches[0] if matches else None

def read_csv(path: Path | None, whitelist: list[str] | None = None):
    if not path or not path.is_file():
        return None
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        if not reader.fieldnames:
            return None
        fields = [f for f in reader.fieldnames if whitelist is None or f in whitelist]
        if not fields:
            return None
        rows = []
        for row in reader:
            rows.append({key: (row.get(key) or "").strip() for key in fields})
            if len(rows) >= MAX_ROWS:
                break
        return {"rows": rows, "columns": fields, "source": path.name}

def iso_now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")

def run_entry(run: dict, scanner_status: str):
    return {
        "id": str(run.get("id", "")),
        "run_number": run.get("run_number"),
        "event": run.get("event", ""),
        "mode": run.get("mode", ""),
        "conclusion": run.get("conclusion", ""),
        "started_at": run.get("run_started_at") or run.get("created_at", ""),
        "completed_at": run.get("updated_at", ""),
        "url": run.get("html_url", ""),
        "scanner_status": scanner_status,
    }

def history_add(old: dict, entry: dict):
    history = list(old.get("history") or [])
    key = str(entry.get("id") or "")
    if key and not any(str(item.get("id") or "") == key for item in history):
        history.insert(0, entry)
    return history[:MAX_HISTORY]

def write_json(path: Path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)

def copy_report(path: Path | None, destination: Path, files: list):
    if not path or not path.is_file():
        return
    destination.mkdir(parents=True, exist_ok=True)
    target = destination / path.name
    shutil.copyfile(path, target)
    files.append({"name": path.name, "path": str(target).replace("\\", "/")})

def publish_nse(artifacts: Path, data_root: Path, run: dict, signal_log: Path | None = None, signal_outcomes: Path | None = None):
    target = data_root / "nse-v8"
    old = load_json(target / "latest.json")
    artifact = find_file(artifacts, "v8_eod_watchlist.csv")
    parsed = read_csv(artifact, NSE_COLUMNS)
    success = bool(parsed is not None and str(run.get("conclusion", "")).lower() == "success")
    scanner_status = "SUCCESS" if success else ("WORKFLOW_FAILED" if str(run.get("conclusion", "")).lower() == "failure" and parsed is not None else ("FAILED" if str(run.get("conclusion", "")).lower() == "failure" else "SKIPPED_OR_NO_REPORT"))
    entry = run_entry(run, scanner_status)
    history = history_add(old, entry)
    if success:
        rows = parsed["rows"]
        dates = [r.get("EODDate") or r.get("AsOfDate") for r in rows if r.get("EODDate") or r.get("AsOfDate")]
        asof = max(dates) if dates else ""
        summary = {
            "watch_count": sum(str(r.get("EODWatchlistStatus", "")).upper() == "WATCH" for r in rows),
            "wait_for_data_count": sum("WAIT" in str(r.get("EODWatchlistStatus", "")).upper() for r in rows),
            "row_count": len(rows),
        }
        shutil.rmtree(target / "reports", ignore_errors=True)
        files = []
        copy_report(artifact, target / "reports", files)
        signal_log_data = read_csv(signal_log, ["EODDate", "TckrSymb", "EODWatchlistStatus", "DeliveryCategory", "LiquidityTier", "RVOL", "SetupType", "TrendClassification", "RelativeStrengthNifty", "V8Score", "EntryZoneLow", "EntryZoneHigh", "StopLoss", "Target/RiskReward", "ClsPric", "Result5D", "Result10D", "Result20D", "MFE", "MAE"])
        signal_outcome_data = read_csv(signal_outcomes, ["EODDate", "TckrSymb", "HorizonSessions", "OutcomeStatus", "HorizonEndDate", "EntryReference", "EntryReferenceType", "CloseReturnPct", "MFE_Pct", "MAE_Pct", "ObservedSessionCount", "PriceSource", "FeesSlippageAssumption"])
        signal_history_rows = signal_log_data["rows"] if signal_log_data else []
        signal_outcome_rows = signal_outcome_data["rows"] if signal_outcome_data else []
        signal_history_rows.sort(key=lambda row: (row.get("EODDate", ""), row.get("TckrSymb", "")), reverse=True)
        signal_context = {(row.get("EODDate", ""), row.get("TckrSymb", "")): row for row in signal_history_rows}
        for outcome in signal_outcome_rows:
            context = signal_context.get((outcome.get("EODDate", ""), outcome.get("TckrSymb", "")), {})
            for field in ("EODWatchlistStatus", "V8Score", "SetupType", "DeliveryCategory"):
                if context.get(field) not in (None, ""):
                    outcome[field] = context[field]
        signal_outcome_rows.sort(key=lambda row: (row.get("EODDate", ""), row.get("TckrSymb", ""), row.get("HorizonSessions", "")), reverse=True)
        tables = {"watchlist": rows, "signal_history": signal_history_rows, "signal_outcomes": signal_outcome_rows}
        copy_report(signal_log, target / "history", files)
        copy_report(signal_outcomes, target / "history", files)
        status = {
            "status": "AVAILABLE", "scanner_status": scanner_status,
            "as_of_date": asof, "last_success_at": entry["completed_at"],
            "source": "validated nse-v8-reports workflow artifact",
            "message": "Latest NSE V8 EOD report is available.",
            "warnings": [] if str(run.get("conclusion", "")).lower() == "success" else ["Workflow conclusion was not success after the validated scanner report was created."],
        }
        payload = {
            "schema_version": SCHEMA_VERSION, "system": "NSE_V8",
            "generated_at_utc": iso_now(), "run": entry, "data_status": status,
            "summary": summary, "tables": tables,
            "files": files, "history": history,
        }
    else:
        previous_status = old.get("data_status") or {}
        had_success = previous_status.get("last_success_at") and old.get("tables", {}).get("watchlist") is not None
        status = {
            "status": "STALE" if had_success else "UNAVAILABLE",
            "scanner_status": scanner_status,
            "as_of_date": previous_status.get("as_of_date", ""),
            "last_success_at": previous_status.get("last_success_at", ""),
            "source": previous_status.get("source", "No validated report artifact"),
            "message": "Latest workflow did not produce a validated NSE V8 watchlist. Previous successful data is retained with its original date." if had_success else "No successful NSE V8 watchlist has been published yet.",
            "warnings": ["Latest workflow: " + scanner_status],
        }
        payload = dict(old)
        payload.update({"schema_version": SCHEMA_VERSION, "system": "NSE_V8", "generated_at_utc": iso_now(), "run": entry, "data_status": status, "history": history})
        payload.setdefault("summary", {})
        payload.setdefault("tables", {"watchlist": []})
        payload.setdefault("files", [])
    write_json(target / "latest.json", payload)

def publish_ecms(artifacts: Path, data_root: Path, run: dict):
    target = data_root / "ecms"
    old = load_json(target / "latest.json")
    execution_path = find_file(artifacts, "ecms_execution_status.json")
    execution = load_json(execution_path) if execution_path else {}
    mode = str(execution.get("mode") or run.get("mode") or "").lower()
    if mode not in {"eod", "morning", "manual-observation"}:
        # Infer only from exact report filenames; unknown stays unknown.
        mode = "eod" if find_file(artifacts, "volume_gainers_eod_research.csv") else (
            "morning" if find_file(artifacts, "volume_gainers_morning_recheck.csv") else (
                "manual-observation" if find_file(artifacts, "volume_gainers_manual_observation_recheck.csv") else "unknown"
            )
        )
    report_name = {
        "eod": "volume_gainers_eod_research.csv",
        "morning": "volume_gainers_morning_recheck.csv",
        "manual-observation": "volume_gainers_manual_observation_recheck.csv",
    }.get(mode)
    page_name = {
        "eod": "volume_gainers_eod_nse_page.csv",
        "morning": "volume_gainers_morning_nse_page.csv",
        "manual-observation": "volume_gainers_manual_observation_nse_page.csv",
    }.get(mode)
    research_path = find_file(artifacts, report_name) if report_name else None
    page_path = find_file(artifacts, page_name) if page_name else None
    summary_name = {
        "eod": "volume_gainers_eod_summary.json",
        "morning": "volume_gainers_morning_summary.json",
        "manual-observation": "volume_gainers_manual_observation_summary.json",
    }.get(mode)
    summary_path = find_file(artifacts, summary_name) if summary_name else None
    summary = load_json(summary_path) if summary_path else {}
    research = read_csv(research_path, ECMS_COLUMNS)
    page = read_csv(page_path, ["TckrSymb", "Symbol", "symbol", "SymbolName", "CompanyName", "company", "Series", "series", "LastPrice", "LTP", "ltp", "ChangePct", "change_pct", "Volume", "volume", "Turnover", "turnover", "PageVolume", "AvgVolume1W", "AvgVolume2W", "VolumeChangePct1W", "VolumeChangePct2W", "VolumeChangeTimes1W", "VolumeChangeTimes2W", "PageVolumeDataStatus", "PageVolumeSourceField", "MainBoardEligible", "PageUniverseStatus"])
    exec_status = str(execution.get("status", "")).upper()
    summary_status = str(summary.get("status", "")).upper()
    success = bool(research is not None and summary_status == "PASS" and exec_status not in {"SKIPPED", "FAILED", "ERROR", "WAIT_FOR_DATA"} and str(run.get("conclusion", "")).lower() == "success")
    scanner_status = "SUCCESS" if success else ("WORKFLOW_FAILED" if str(run.get("conclusion", "")).lower() == "failure" else (exec_status or "SKIPPED_OR_NO_REPORT"))
    entry = run_entry({**run, "mode": mode.upper()}, scanner_status)
    history = history_add(old, entry)
    if success:
        rows = research["rows"]
        asof = str(summary.get("scan_date_ist") or summary.get("eod_date_ist") or summary.get("data_as_of_date_ist") or execution.get("date_ist") or "")
        tables = dict(old.get("tables") or {})
        mode_table = {"eod": "eod_research", "morning": "morning_research", "manual-observation": "manual_research"}[mode]
        page_table = {"eod": "eod_page", "morning": "morning_page", "manual-observation": "manual_page"}[mode]
        tables[mode_table] = rows
        tables[page_table] = page["rows"] if page else []
        shutil.rmtree(target / "reports", ignore_errors=True)
        files = []
        copy_report(research_path, target / "reports", files)
        copy_report(page_path, target / "reports", files)
        copy_report(summary_path, target / "reports", files)
        copy_report(execution_path, target / "reports", files)
        status = {
            "status": "AVAILABLE", "scanner_status": scanner_status,
            "as_of_date": asof, "last_success_at": entry["completed_at"],
            "source": "validated ECMS workflow artifact",
            "message": "Latest ECMS " + mode.upper() + " research report is available.",
            "warnings": [] if str(run.get("conclusion", "")).lower() == "success" else ["Workflow conclusion was not success after the validated ECMS report was created."],
        }
        payload = {
            "schema_version": SCHEMA_VERSION, "system": "ECMS",
            "generated_at_utc": iso_now(), "run": entry, "data_status": status,
            "summary": summary, "tables": tables, "files": files, "history": history,
        }
    else:
        previous_status = old.get("data_status") or {}
        had_success = bool(previous_status.get("last_success_at"))
        status = {
            "status": "STALE" if had_success else "UNAVAILABLE",
            "scanner_status": scanner_status,
            "as_of_date": previous_status.get("as_of_date", ""),
            "last_success_at": previous_status.get("last_success_at", ""),
            "source": previous_status.get("source", "No validated ECMS report artifact"),
            "message": "Latest ECMS workflow did not produce a validated research report. Previous successful data is retained with its original date." if had_success else "No successful ECMS research report has been published yet.",
            "warnings": [str(execution.get("reason") or summary.get("status") or scanner_status)],
        }
        payload = dict(old)
        payload.update({"schema_version": SCHEMA_VERSION, "system": "ECMS", "generated_at_utc": iso_now(), "run": entry, "data_status": status, "history": history})
        payload.setdefault("summary", {})
        payload.setdefault("tables", {})
        payload.setdefault("files", [])
    write_json(target / "latest.json", payload)

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--artifacts", required=True, type=Path)
    parser.add_argument("--data-root", default="data", type=Path)
    parser.add_argument("--run-json", required=True, type=Path)
    parser.add_argument("--system", choices=("NSE_V8", "ECMS"), required=True)
    parser.add_argument("--signal-log", type=Path)
    parser.add_argument("--signal-outcomes", type=Path)
    args = parser.parse_args()
    run = load_json(args.run_json)
    if args.system == "NSE_V8":
        publish_nse(args.artifacts, args.data_root, run, args.signal_log, args.signal_outcomes)
    else:
        publish_ecms(args.artifacts, args.data_root, run)
    print(f"DASHBOARD_DATA_PUBLISHED={args.system}")
    print(f"DASHBOARD_DATA_ROOT={args.data_root}")

if __name__ == "__main__":
    main()
