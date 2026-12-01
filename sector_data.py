"""Refresh NSE V8 sector/thematic index membership and historical closes.

Sector membership is fetched from official NSE Indices constituent CSVs using
known filename variants. Sector index closes are read from NSE's official daily
all-indices archive (ind_close_all_DDMMYYYY.csv), not guessed Yahoo symbols.
Unavailable/invalid feeds remain absent and are never converted to PASS.
"""
from __future__ import annotations

import json
import re
import time
from html import unescape
from html.parser import HTMLParser
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from io import BytesIO, StringIO
from pathlib import Path
from typing import Any

import pandas as pd
import requests

from nse_trading_calendar import CalendarCoverageError, is_trading_session

INPUT_DIR = Path("data") / "inputs"
CACHE_DIR = Path("data") / "cache" / "sector_index_daily"
CONSTITUENT_CACHE_DIR = Path("data") / "cache" / "sector_constituents"
# Index constituent membership changes infrequently; reuse official CSVs for
# 24 hours across EOD/premarket runs, then refresh from the official source.
CONSTITUENT_CACHE_TTL_SECONDS = 24 * 60 * 60
# EOD and premarket runs share this cooldown to avoid repeating failed NSE archive requests.
ARCHIVE_REVALIDATION_COOLDOWN_SECONDS = 12 * 60 * 60
MAP_PATH = INPUT_DIR / "sector_map.csv"
HISTORY_PATH = INPUT_DIR / "sector_history.csv"
MAP_COLUMNS = ["TckrSymb", "Sector", "SectorIndexSymbol"]
HISTORY_COLUMNS = ["Date", "Sector", "Close"]

# (sector label, candidate official constituent CSV names, NSE daily index name,
#  symbol reserved for optional intraday_bars.csv index confirmation)
SECTOR_INDICES = [
    ("Nifty Auto", ["ind_niftyautolist.csv", "ind_niftyauto_list.csv"], "Nifty Auto", "NIFTY AUTO"),
    ("Nifty Bank", ["ind_niftybanklist.csv", "ind_niftybank_list.csv"], "Nifty Bank", "NIFTY BANK"),
    ("Nifty Financial Services", ["ind_niftyfinancelist.csv", "ind_niftyfinancialserviceslist.csv", "ind_niftyfinancialservices_list.csv"], "Nifty Financial Services", "NIFTY FINANCIAL SERVICES"),
    ("Nifty FMCG", ["ind_niftyfmcglist.csv", "ind_niftyfmcg_list.csv"], "Nifty FMCG", "NIFTY FMCG"),
    ("Nifty IT", ["ind_niftyitlist.csv", "ind_niftyit_list.csv"], "Nifty IT", "NIFTY IT"),
    ("Nifty Media", ["ind_niftymedialist.csv", "ind_niftymedia_list.csv"], "Nifty Media", "NIFTY MEDIA"),
    ("Nifty Metal", ["ind_niftymetallist.csv", "ind_niftymetal_list.csv"], "Nifty Metal", "NIFTY METAL"),
    ("Nifty Pharma", ["ind_niftypharmalist.csv", "ind_niftypharma_list.csv"], "Nifty Pharma", "NIFTY PHARMA"),
    ("Nifty PSU Bank", ["ind_niftypsubanklist.csv", "ind_niftypsubank_list.csv"], "Nifty PSU Bank", "NIFTY PSU BANK"),
    ("Nifty Realty", ["ind_niftyrealtylist.csv", "ind_niftyrealty_list.csv"], "Nifty Realty", "NIFTY REALTY"),
    ("Nifty Consumer Durables", ["ind_niftyconsumerdurableslist.csv", "ind_niftyconsumerdurables_list.csv"], "Nifty Consumer Durables", "NIFTY CONSUMER DURABLES"),
    ("Nifty Oil and Gas", ["ind_niftyoilgaslist.csv", "ind_niftyoilgas_list.csv"], "Nifty Oil & Gas", "NIFTY OIL & GAS"),
    ("Nifty Healthcare", ["ind_niftyhealthcarelist.csv", "ind_niftyhealthcare_list.csv"], "Nifty Healthcare", "NIFTY HEALTHCARE"),
    ("Nifty Capital Goods", ["ind_niftycapitalgoodslist.csv", "ind_niftycapitalgoods_list.csv"], "Nifty Capital Goods", "NIFTY CAPITAL GOODS"),
    ("Nifty Chemicals", ["ind_niftychemicalslist.csv", "ind_niftychemicals_list.csv"], "Nifty Chemicals", "NIFTY CHEMICALS"),
    ("Nifty Power", ["ind_niftypowerlist.csv", "ind_niftypower_list.csv"], "Nifty Power", "NIFTY POWER"),
    ("Nifty Private Bank", ["ind_nifty_privatebanklist.csv", "ind_nifty_privatebank_list.csv", "ind_niftyprivatebanklist.csv"], "Nifty Private Bank", "NIFTY PRIVATE BANK"),
    ("Nifty Insurance", ["ind_niftyinsurancelist.csv", "ind_niftyinsurance_list.csv"], "Nifty Insurance", "NIFTY INSURANCE"),
    ("Nifty Consumer Services", ["ind_niftyconsumerserviceslist.csv", "ind_niftyconsumerservices_list.csv"], "Nifty Consumer Services", "NIFTY CONSUMER SERVICES"),
    ("Nifty Telecommunications", ["ind_niftyTelecommunications_list.csv", "ind_niftytelecommunications_list.csv", "ind_niftytelecommunicationslist.csv", "ind_niftytelecomlist.csv", "ind_niftytelecom_list.csv"], "Nifty Telecommunications", "NIFTY TELECOMMUNICATIONS"),
    # Official thematic/sectoral benchmarks needed for precise classification of
    # construction, transport/logistics and textile issuers that do not belong
    # to the original 20 tracked indices.
    ("Nifty Construction", ["ind_niftyconstructionlist.csv", "ind_niftyconstruction_list.csv"], "Nifty Construction", "NIFTY CONSTRUCTION"),
    ("Nifty Transportation and Logistics", ["ind_niftytransportationlogisticslist.csv", "ind_niftytransportation_logistics_list.csv", "ind_niftytransportationlogistics_list.csv", "ind_niftytransportationandlogistics_list.csv", "ind_niftytransportation_logisticslist.csv"], "Nifty Transportation & Logistics", "NIFTY TRANSPORTATION AND LOGISTICS"),
    ("Nifty Non-Cyclical Consumer", ["ind_niftynoncyclicalconsumerlist.csv", "ind_nifty_non_cyclical_consumer_list.csv", "ind_niftynoncyclicalconsumer_list.csv", "ind_nifty_noncyclicalconsumer_list.csv", "ind_nifty_non_cyclical_consumerlist.csv"], "Nifty Non-Cyclical Consumer Index", "NIFTY NON-CYCLICAL CONSUMER"),
]

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
    "Accept": "text/csv,text/plain,*/*",
    "Referer": "https://www.niftyindices.com/indices/equity/sectoral-indices/nifty-auto",
}
NSE_HEADERS = {
    "User-Agent": HEADERS["User-Agent"],
    "Accept": "application/json,text/plain,*/*",
    "Accept-Language": "en-US,en;q=0.9",
    "Connection": "keep-alive",
    "Referer": "https://www.nseindia.com/",
    "Sec-Fetch-Dest": "empty",
    "Sec-Fetch-Mode": "cors",
    "Sec-Fetch-Site": "same-origin",
}


def _clean_symbol(value: Any) -> str:
    if value is None or pd.isna(value):
        return ""
    value = str(value).strip().upper()
    return value if value and value not in {"NAN", "NONE", "-"} else ""


def _normalise_name(value: Any) -> str:
    return " ".join(str(value or "").strip().upper().replace("&", "AND").split())


def _normalise_index_name(value: Any) -> str:
    """Normalize official index names despite the archive's optional INDEX suffix."""
    name = _normalise_name(value)
    return re.sub(r"\s+INDEX$", "", name).strip()


def _archive_sector_coverage(frame: pd.DataFrame) -> set[str]:
    """Return the configured tracked sectors present in an official archive CSV.

    Coverage is based only on normalized official Index Name values. Unknown
    names and malformed frames do not count toward completeness.
    """
    if frame is None or frame.empty or "Index Name" not in frame.columns:
        return set()
    expected = {_normalise_index_name(item[2]): item[0] for item in SECTOR_INDICES}
    found: set[str] = set()
    for raw_name in frame["Index Name"].dropna().tolist():
        normalized = _normalise_index_name(raw_name)
        if normalized in expected:
            found.add(expected[normalized])
    return found


def _constituent_rows_from_content(content: bytes, sector: str, index_symbol: str, source_name: str):
    """Parse an official constituent CSV and return rows plus a diagnostic reason."""
    if not content or b"<html" in content[:1500].lower() or b"<!doctype html" in content[:1500].lower():
        return [], f"HTML/empty response for {source_name}"
    try:
        frame = pd.read_csv(BytesIO(content))
    except Exception as exc:
        return [], f"CSV parse error for {source_name}: {type(exc).__name__}: {exc}"
    symbol_col = next((c for c in frame.columns if str(c).strip().casefold() in {"symbol", "ticker", "ticker symbol"}), None)
    if symbol_col is None:
        return [], f"no Symbol column in {source_name}: {list(frame.columns)}"
    symbols = sorted({_clean_symbol(v) for v in frame[symbol_col].tolist()} - {""})
    if not symbols:
        return [], f"empty Symbol column in {source_name}"
    return [
        {"TckrSymb": symbol, "Sector": sector, "SectorIndexSymbol": index_symbol}
        for symbol in symbols
    ], ""


def _download_constituents(session: requests.Session, sector: str, filenames: list[str], index_symbol: str) -> list[dict[str, str]]:
    """Use a short-lived official CSV cache; refresh expired data from NSE Indices."""
    cache_key = re.sub(r"[^A-Z0-9]+", "_", sector.upper()).strip("_")
    cache_path = CONSTITUENT_CACHE_DIR / f"{cache_key}.csv"
    metadata_path = CONSTITUENT_CACHE_DIR / f"{cache_key}.json"
    now = time.time()

    if cache_path.exists():
        try:
            metadata = json.loads(metadata_path.read_text(encoding="utf-8")) if metadata_path.exists() else {}
            fetched_at = float(metadata.get("fetched_at_epoch", cache_path.stat().st_mtime))
            age_seconds = max(0.0, now - fetched_at)
            if age_seconds <= CONSTITUENT_CACHE_TTL_SECONDS:
                source_name = str(metadata.get("source_filename") or cache_path.name)
                cached_rows, cache_error = _constituent_rows_from_content(
                    cache_path.read_bytes(), sector, index_symbol, source_name
                )
                if cached_rows:
                    print(
                        f"[SECTOR] Constituents CACHE_HIT: {sector} "
                        f"({len(cached_rows)} symbols; age_hours={age_seconds / 3600:.1f})"
                    )
                    return cached_rows
                print(f"[SECTOR] Constituents CACHE_INVALID: {sector}: {cache_error}")
            else:
                print(
                    f"[SECTOR] Constituents CACHE_EXPIRED: {sector} "
                    f"age_hours={age_seconds / 3600:.1f}; refreshing official CSV"
                )
        except Exception as exc:
            print(f"[SECTOR] Constituents CACHE_READ_ERROR: {sector}: {type(exc).__name__}: {exc}")

    last_error = "no candidate filenames"
    for filename in filenames:
        url = f"https://www.niftyindices.com/IndexConstituent/{filename}"
        try:
            response = session.get(url, headers=HEADERS, timeout=15)
            if response.status_code != 200:
                last_error = f"HTTP {response.status_code} for {filename}"
                continue
            content = response.content or b""
            rows, parse_error = _constituent_rows_from_content(content, sector, index_symbol, filename)
            if not rows:
                last_error = parse_error
                continue
            try:
                CONSTITUENT_CACHE_DIR.mkdir(parents=True, exist_ok=True)
                temp_csv = cache_path.with_suffix(".csv.tmp")
                temp_csv.write_bytes(content)
                temp_csv.replace(cache_path)
                metadata = {"fetched_at_epoch": now, "source_filename": filename, "source_url": url}
                temp_json = metadata_path.with_suffix(".json.tmp")
                temp_json.write_text(json.dumps(metadata, sort_keys=True), encoding="utf-8")
                temp_json.replace(metadata_path)
            except Exception as cache_exc:
                print(f"[SECTOR] Constituents CACHE_WRITE_ERROR: {sector}: {type(cache_exc).__name__}: {cache_exc}")
            print(f"[SECTOR] Constituents OK: {sector} via {filename} ({len(rows)} symbols)")
            return rows
        except Exception as exc:
            last_error = f"{filename}: {type(exc).__name__}: {exc}"
    print(f"[SECTOR] Constituents unavailable for {sector}: {last_error}")
    return []


def _download_daily_index_file(session: requests.Session, day: pd.Timestamp) -> pd.DataFrame:
    """Load one official NSE all-indices EOD CSV, with explicit archive diagnostics.

    A 404 can mean a holiday or an unpublished report, so both official archive
    hosts are tried. Every outcome is logged to distinguish 404s from access,
    server, HTML/challenge, and CSV-schema problems. Existing cache files are
    preserved and are never deleted by this diagnostic change.
    """
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    date_key = day.strftime("%d%m%Y")
    cache_path = CACHE_DIR / f"ind_close_all_{date_key}.csv"
    validation_path = CACHE_DIR / f"ind_close_all_{date_key}.validation.json"
    cached: pd.DataFrame | None = None
    if cache_path.exists():
        try:
            candidate = pd.read_csv(cache_path)
            if not candidate.empty:
                cached = candidate
                coverage = _archive_sector_coverage(candidate)
                expected_count = len(SECTOR_INDICES)
                if len(coverage) >= expected_count:
                    print(
                        f"[SECTOR][ARCHIVE] CACHE_HIT date={day.date()} "
                        f"rows={len(candidate)} sector_coverage={len(coverage)}/{expected_count}"
                    )
                    return candidate
                print(
                    f"[SECTOR][ARCHIVE] CACHE_INCOMPLETE date={day.date()} "
                    f"rows={len(candidate)} sector_coverage={len(coverage)}/{expected_count}; revalidating"
                )
            else:
                print(f"[SECTOR][ARCHIVE] CACHE_EMPTY date={day.date()} path={cache_path}")
        except Exception as exc:
            print(f"[SECTOR][ARCHIVE] CACHE_READ_ERROR date={day.date()} error={exc}")

    # A recent failed revalidation is cached separately from the CSV. The CSV
    # remains partial (or absent); this only suppresses duplicate network retries.
    try:
        validation = json.loads(validation_path.read_text(encoding="utf-8"))
        attempted_at = float(validation.get("attempted_at_epoch", 0))
        age_seconds = max(0.0, time.time() - attempted_at)
        if (
            validation.get("status") in {"REVALIDATION_FAILED", "FETCH_FAILED", "DATE_UNAVAILABLE"}
            and age_seconds < ARCHIVE_REVALIDATION_COOLDOWN_SECONDS
        ):
            coverage_count = len(_archive_sector_coverage(cached)) if cached is not None else 0
            print(
                f"[SECTOR][ARCHIVE] REVALIDATION_COOLDOWN date={day.date()} "
                f"age_minutes={age_seconds / 60:.1f} coverage={coverage_count}/{len(SECTOR_INDICES)} "
                f"status={validation.get('status')}; no duplicate network request"
            )
            return cached if cached is not None else pd.DataFrame()
    except (OSError, ValueError, TypeError):
        pass

    urls = [
        f"https://archives.nseindia.com/content/indices/ind_close_all_{date_key}.csv",
        f"https://nsearchives.nseindia.com/content/indices/ind_close_all_{date_key}.csv",
    ]
    errors: list[str] = []
    for url in urls:
        host = url.split('/')[2]
        try:
            response = session.get(url, headers=NSE_HEADERS, timeout=25)
            content = response.content or b""
            content_type = response.headers.get("Content-Type", "(missing)")
            preview = content[:100].decode("utf-8", "replace").replace("\r", " ").replace("\n", " ")
            redirect_chain = []
            for prior in getattr(response, "history", []) or []:
                redirect_chain.append({
                    "status": getattr(prior, "status_code", None),
                    "url": getattr(prior, "url", ""),
                    "location": getattr(getattr(prior, "headers", {}), "get", lambda *_: "")("Location", ""),
                })
            final_url = getattr(response, "url", url)
            print(
                f"[SECTOR][ARCHIVE] FETCH date={day.date()} host={host} "
                f"status={response.status_code} content_type={content_type!r} "
                f"bytes={len(content)} final_url={final_url!r} "
                f"redirects={redirect_chain!r} preview={preview!r}"
            )
            if response.status_code == 404:
                errors.append(f"HTTP 404 from {host}")
                continue
            if response.status_code != 200:
                errors.append(f"HTTP {response.status_code} from {host}")
                continue
            if (
                not content
                or b"<html" in content[:1500].lower()
                or b"<!doctype html" in content[:1500].lower()
            ):
                errors.append(f"HTTP 200 but non-CSV/HTML response from {host}")
                continue
            try:
                frame = pd.read_csv(BytesIO(content))
            except Exception as exc:
                errors.append(f"CSV parse error from {host}: {exc}")
                continue
            if frame.empty:
                errors.append(f"empty CSV from {host}")
                continue
            coverage = _archive_sector_coverage(frame)
            expected_count = len(SECTOR_INDICES)
            if len(coverage) < expected_count:
                errors.append(f"incomplete sector coverage {len(coverage)}/{expected_count} from {host}")
                print(
                    f"[SECTOR][ARCHIVE] CSV_INCOMPLETE date={day.date()} host={host} "
                    f"rows={len(frame)} sector_coverage={len(coverage)}/{expected_count}"
                )
                continue
            print(
                f"[SECTOR][ARCHIVE] CSV_OK date={day.date()} host={host} "
                f"rows={len(frame)} sector_coverage={len(coverage)}/{expected_count}"
            )
            frame.to_csv(cache_path, index=False)
            validation_path.unlink(missing_ok=True)
            print(f"[SECTOR][ARCHIVE] CACHE_REFRESHED date={day.date()} sector_coverage={len(coverage)}/{expected_count}")
            return frame
        except Exception as exc:
            errors.append(f"{host}: {type(exc).__name__}: {exc}")
            print(f"[SECTOR][ARCHIVE] REQUEST_ERROR date={day.date()} host={host} error={type(exc).__name__}: {exc}")

    validation_status = (
        "DATE_UNAVAILABLE" if errors and all("HTTP 404" in item for item in errors)
        else "REVALIDATION_FAILED" if cached is not None
        else "FETCH_FAILED"
    )
    validation_path.write_text(
        json.dumps({
            "date": day.date().isoformat(),
            "attempted_at_epoch": time.time(),
            "status": validation_status,
            "cached_coverage": len(_archive_sector_coverage(cached)) if cached is not None else 0,
            "expected_coverage": len(SECTOR_INDICES),
            "errors": errors,
        }, sort_keys=True),
        encoding="utf-8",
    )

    if cached is not None:
        print(
            f"[SECTOR][ARCHIVE] CACHE_FALLBACK date={day.date()} "
            f"sector_coverage={len(_archive_sector_coverage(cached))}/{len(SECTOR_INDICES)} "
            "reason=official_revalidation_unavailable; cooldown sidecar saved"
        )
        return cached

    if errors and all("HTTP 404" in item for item in errors):
        print(
            f"[SECTOR][ARCHIVE] DATE_UNAVAILABLE date={day.date()} "
            "both official archive hosts returned HTTP 404 (holiday, unpublished report, or unavailable date); retry cooldown saved"
        )
    elif errors:
        print(f"[SECTOR][ARCHIVE] FETCH_FAILED date={day.date()} details={' ; '.join(errors)}; retry cooldown saved")
    return pd.DataFrame()



def load_nifty50_index_history_from_archive(
    asof_date: Any,
    min_bars: int = 50,
    max_calendar_days: int = 110,
) -> pd.DataFrame:
    """Build exact-date Nifty 50 closes from official NSE daily archives.

    Reuses official all-indices CSVs cached under data/cache/sector_index_daily.
    Never substitutes another date/index or a synthetic close. Requires at least
    min_bars distinct official sessions including the exact requested EOD.
    """
    asof = pd.to_datetime(asof_date, errors="coerce")
    if pd.isna(asof):
        raise ValueError(f"Invalid Nifty 50 as-of date: {asof_date!r}")
    asof = pd.Timestamp(asof).normalize()
    if isinstance(min_bars, bool) or int(min_bars) < 1:
        raise ValueError("min_bars must be a positive integer")
    if isinstance(max_calendar_days, bool) or int(max_calendar_days) < 1:
        raise ValueError("max_calendar_days must be a positive integer")

    session = requests.Session()
    closes: dict[pd.Timestamp, float] = {}
    for offset in range(int(max_calendar_days)):
        day = asof - pd.Timedelta(days=offset)
        try:
            if not is_trading_session(day.date()):
                continue
        except CalendarCoverageError as exc:
            raise RuntimeError(f"WAIT_FOR_DATA: official NSE calendar coverage unavailable: {exc}") from exc

        frame = _download_daily_index_file(session, day)
        if frame is None or frame.empty:
            continue
        columns = {str(column).strip().casefold(): column for column in frame.columns}
        name_col = next((columns[key] for key in ("index name", "index_name", "index") if key in columns), None)
        date_col = next((columns[key] for key in ("index date", "index_date", "date") if key in columns), None)
        close_col = next((columns[key] for key in (
            "closing index value", "close index value", "closing value",
            "close value", "closing", "close",
        ) if key in columns), None)
        if name_col is None or date_col is None or close_col is None:
            print(f"[NIFTY][NSE_ARCHIVE] WAIT_FOR_DATA schema date={day.date()} columns={list(frame.columns)}")
            continue

        for _, record in frame.iterrows():
            if _normalise_index_name(record.get(name_col, "")) != "NIFTY 50":
                continue
            record_date = pd.to_datetime(record.get(date_col), errors="coerce", dayfirst=True)
            close = pd.to_numeric(record.get(close_col), errors="coerce")
            if pd.isna(record_date) or pd.isna(close) or float(close) <= 0:
                continue
            record_date = pd.Timestamp(record_date).normalize()
            if record_date != day.normalize() or record_date > asof:
                continue
            value = float(close)
            if value == float("inf") or value == float("-inf"):
                continue
            closes[record_date] = value

        if len(closes) >= int(min_bars) and asof in closes:
            break
        time.sleep(0.08)

    history = pd.DataFrame(
        [{"Date": day, "NiftyClose": close} for day, close in sorted(closes.items())],
        columns=["Date", "NiftyClose"],
    )
    if len(history) < int(min_bars) or history.empty or pd.Timestamp(history.iloc[-1]["Date"]).normalize() != asof:
        latest = pd.Timestamp(history["Date"].max()).date() if not history.empty else "NONE"
        raise RuntimeError(
            f"WAIT_FOR_DATA: official NSE Nifty 50 archive has {len(history)}/{int(min_bars)} "
            f"distinct closes through {latest}; exact EOD {asof.date()} is required."
        )
    return history.tail(260).reset_index(drop=True)



def _history_from_nse_archive(session: requests.Session, asof: pd.Timestamp) -> tuple[list[dict[str, Any]], int]:
    """Fetch 45 prior weekdays of official NSE index closes; retain exact-date rows only."""
    index_lookup = {
        _normalise_index_name(index_name): sector
        for sector, _files, index_name, _symbol in SECTOR_INDICES
    }
    # The official daily archive inconsistently includes a trailing "Index"
    # suffix (for example, "Nifty Healthcare Index" and "Nifty Power Index").
    # Strip only that exact terminal suffix; never use fuzzy/substring matching.
    index_lookup.update({
        _normalise_index_name(index_name + " Index"): sector
        for sector, _files, index_name, _symbol in SECTOR_INDICES
    })
    collected: dict[tuple[str, str], float] = {}
    exact_sectors: set[str] = set()
    # Search the official NSE equity-session calendar, including special sessions.
    for offset in range(0, 64):
        day = asof - pd.Timedelta(days=offset)
        try:
            if not is_trading_session(day.date()):
                continue
        except CalendarCoverageError as exc:
            raise RuntimeError(f"WAIT_FOR_DATA: {exc}") from exc
        frame = _download_daily_index_file(session, day)
        if not frame.empty:
            cols = {str(c).strip().casefold(): c for c in frame.columns}
            name_col = next((cols[k] for k in ("index name", "index_name", "index") if k in cols), None)
            date_col = next((cols[k] for k in ("index date", "index_date", "date") if k in cols), None)
            # NSE's documented archive header is usually "Closing Index Value".
            # Accept older/alternate spellings as well.
            close_col = next((cols[k] for k in (
                "closing index value", "close index value", "closing value",
                "close value", "closing", "close",
            ) if k in cols), None)
            if name_col is None or close_col is None:
                print(f"[SECTOR] Unrecognized index CSV schema for {day.date()}: {list(frame.columns)}")
            if name_col is not None and close_col is not None:
                # Diagnostic only: expose official Healthcare-labelled rows on the
                # exact as-of archive date so a naming mismatch can be proven from
                # source data. This does not map aliases or infer a close.
                if pd.Timestamp(day).normalize() == pd.Timestamp(asof).normalize():
                    health_rows = []
                    for _, health_row in frame.iterrows():
                        raw_name = str(health_row.get(name_col, "")).strip()
                        norm_name = _normalise_index_name(raw_name)
                        if "HEALTH" in norm_name:
                            health_rows.append({
                                "raw_name": raw_name,
                                "normalized_name": norm_name,
                                "date": str(health_row.get(date_col, "")) if date_col is not None else "(no date column)",
                                "close": str(health_row.get(close_col, "")),
                                "lookup_match": index_lookup.get(norm_name),
                            })
                    print(
                        f"[SECTOR][ARCHIVE][HEALTHCARE_DIAGNOSTIC] "
                        f"url_date={pd.Timestamp(day).date()} asof={pd.Timestamp(asof).date()} "
                        f"rows={health_rows!r}"
                    )
                    # Explicitly report which configured indices are absent from the
                    # official daily archive for this exact date. This is diagnostic
                    # only: missing closes are never inferred or filled with another index.
                    raw_index_names = sorted({
                        str(value).strip() for value in frame[name_col].tolist()
                        if str(value).strip()
                    })
                    archive_matched_sectors = {
                        index_lookup[_normalise_index_name(raw_name)]
                        for raw_name in raw_index_names
                        if _normalise_index_name(raw_name) in index_lookup
                    }
                    expected_sectors = {item[0] for item in SECTOR_INDICES}
                    missing_sectors = sorted(expected_sectors - archive_matched_sectors)
                    unmatched_nifty_names = sorted(
                        name for name in raw_index_names
                        if "NIFTY" in _normalise_name(name)
                        and _normalise_index_name(name) not in index_lookup
                    )
                    print(
                        f"[SECTOR][ARCHIVE][INDEX_NAME_DIAGNOSTIC] "
                        f"date={pd.Timestamp(day).date()} "
                        f"expected={len(expected_sectors)} matched={len(archive_matched_sectors)} "
                        f"missing_sectors={missing_sectors!r} "
                        f"unmatched_nifty_names_sample={unmatched_nifty_names[:40]!r}"
                    )
                for _, row in frame.iterrows():
                    norm = _normalise_index_name(row.get(name_col, ""))
                    sector = index_lookup.get(norm)
                    if not sector:
                        continue
                    close = pd.to_numeric(row.get(close_col), errors="coerce")
                    if pd.isna(close) or float(close) <= 0:
                        continue
                    date_value = pd.to_datetime(row.get(date_col), errors="coerce", dayfirst=True) if date_col is not None else pd.Timestamp(day)
                    if pd.isna(date_value):
                        date_value = pd.Timestamp(day)
                    actual_date = pd.Timestamp(date_value).normalize()
                    # Trust the date in the CSV, not the URL date.
                    if actual_date > asof or actual_date < asof - pd.Timedelta(days=70):
                        continue
                    collected[(actual_date.strftime("%Y-%m-%d"), sector)] = float(close)
                    if actual_date == asof:
                        exact_sectors.add(sector)
        # stop once each tracked sector has >=21 distinct dates through asof and exact asof close
        if offset >= 28:
            enough = True
            for sector, _files, _name, _symbol in SECTOR_INDICES:
                dates = [pd.Timestamp(d) for (d, sec) in collected if sec == sector and pd.Timestamp(d) <= asof]
                if sector not in exact_sectors or len(set(dates)) < 21:
                    enough = False
                    break
            if enough:
                break
        time.sleep(0.08)

    rows = [{"Date": date, "Sector": sector, "Close": close} for (date, sector), close in collected.items()]
    return rows, len(exact_sectors)



def _history_from_nse_all_indices_snapshot(
    session: requests.Session,
    asof: pd.Timestamp,
    now: datetime | None = None,
) -> tuple[list[dict[str, Any]], int]:
    """Use the official NSE current-index API only as a forward-only EOD fallback.

    This is deliberately not a historical backfill. It is allowed only for the
    current IST trading date after 15:45, and only exact configured index names
    with positive official last values are accepted.
    """
    asof = pd.Timestamp(asof).normalize()
    now_ist = now.astimezone(ZoneInfo("Asia/Kolkata")) if now is not None else datetime.now(ZoneInfo("Asia/Kolkata"))
    if asof.date() != now_ist.date():
        print(
            f"[SECTOR][NSE_ALL_INDICES] SKIP reason=not_current_IST_date "
            f"asof={asof.date()} today_ist={now_ist.date()}"
        )
        return [], 0
    if now_ist.hour * 60 + now_ist.minute < 15 * 60 + 45:
        print(
            f"[SECTOR][NSE_ALL_INDICES] SKIP reason=before_1545_IST "
            f"now_ist={now_ist.isoformat()}"
        )
        return [], 0
    try:
        if not is_trading_session(asof.date()):
            print(f"[SECTOR][NSE_ALL_INDICES] SKIP reason=not_trading_session date={asof.date()}")
            return [], 0
    except CalendarCoverageError as exc:
        print(f"[SECTOR][NSE_ALL_INDICES] SKIP reason=calendar_coverage date={asof.date()} error={exc}")
        return [], 0

    # The NSE JSON API is cookie/session protected; warm the same session
    # before the single bounded snapshot request.
    _warm_nse_session(session)
    url = "https://www.nseindia.com/api/allIndices"
    try:
        response = session.get(url, headers=NSE_HEADERS, timeout=20)
        content_type = response.headers.get("Content-Type", "(missing)")
        if response.status_code != 200:
            print(
                f"[SECTOR][NSE_ALL_INDICES] HTTP_ERROR status={response.status_code} "
                f"content_type={content_type!r}"
            )
            return [], 0
        payload = response.json()
    except Exception as exc:
        print(f"[SECTOR][NSE_ALL_INDICES] REQUEST_OR_JSON_ERROR {type(exc).__name__}: {exc}")
        return [], 0

    data = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(data, list):
        print("[SECTOR][NSE_ALL_INDICES] INVALID_SCHEMA: expected JSON object with data list")
        return [], 0

    index_lookup = {
        _normalise_index_name(index_name): sector
        for sector, _files, index_name, _symbol in SECTOR_INDICES
    }
    collected: dict[str, float] = {}
    for item in data:
        if not isinstance(item, dict):
            continue
        raw_name = item.get("index") or item.get("indexName") or item.get("name")
        sector = index_lookup.get(_normalise_index_name(raw_name))
        if not sector:
            continue
        raw_close = item.get("last") or item.get("lastPrice") or item.get("close")
        close = pd.to_numeric(raw_close, errors="coerce")
        if pd.isna(close) or float(close) <= 0:
            continue
        collected[sector] = float(close)

    rows = [
        {"Date": asof.strftime("%Y-%m-%d"), "Sector": sector, "Close": close}
        for sector, close in collected.items()
    ]
    print(
        f"[SECTOR][NSE_ALL_INDICES] exact_date_sectors={len(rows)}/{len(SECTOR_INDICES)} "
        f"date={asof.date()} source=official_current_snapshot"
    )
    return rows, len(rows)


def _history_from_niftyindices_api(
    session: requests.Session,
    asof: pd.Timestamp,
    sectors_to_fetch: set[str] | None = None,
) -> tuple[list[dict[str, Any]], int]:
    """Fetch official Nifty Indices historical closes for missing sector indices.

    The public historical-data page is requested first to establish a normal
    session/cookie jar before calling its ASP.NET data endpoint. Some requests
    otherwise return an HTML page instead of the expected JSON payload. The
    bootstrap is best-effort: if it fails, the data request is still attempted.
    Only valid, dated closes returned by the official service are accepted;
    missing/invalid responses remain missing and are never synthesized.
    """
    endpoint = "https://www.niftyindices.com/Backpage.aspx/getHistoricaldatatabletoString"
    history_page = "https://www.niftyindices.com/reports/historical-data"
    start_date = (asof - pd.Timedelta(days=75)).strftime("%d %b %Y")
    end_date = asof.strftime("%d %b %Y")
    headers = {
        **HEADERS,
        "Accept": "application/json, text/javascript, */*; q=0.01",
        "Content-Type": "application/json; charset=utf-8",
        "Origin": "https://www.niftyindices.com",
        "Referer": history_page,
        "X-Requested-With": "XMLHttpRequest",
    }

    def bootstrap_session(reason: str) -> None:
        try:
            page_response = session.get(
                history_page,
                headers={**HEADERS, "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"},
                timeout=5,
            )
            content_type = page_response.headers.get("Content-Type", "(missing)") if hasattr(page_response, "headers") else "(missing)"
            body_size = len(getattr(page_response, "content", b"") or b"")
            print(
                f"[SECTOR][NIFTYINDICES] SESSION_BOOTSTRAP reason={reason} "
                f"status={getattr(page_response, 'status_code', '(missing)')} "
                f"content_type={content_type!r} bytes={body_size}"
            )
        except Exception as exc:
            print(
                f"[SECTOR][NIFTYINDICES] SESSION_BOOTSTRAP_FAILED reason={reason} "
                f"error={type(exc).__name__}: {exc}; continuing with data request"
            )

    # Bootstrap once for this fallback call. Failure is diagnostic, not fatal.
    bootstrap_session("initial")

    rows: list[dict[str, Any]] = []
    exact_sectors: set[str] = set()
    wanted = set(sectors_to_fetch) if sectors_to_fetch is not None else {item[0] for item in SECTOR_INDICES}
    service_unavailable = False
    for sector, _files, official_index_name, _symbol in SECTOR_INDICES:
        if sector not in wanted:
            continue
        api_name = official_index_name.upper().replace("AND", "&")
        inner = (
            "{'name':'" + api_name + "','startDate':'" + start_date
            + "','endDate':'" + end_date + "','indexName':'" + api_name + "'}"
        )
        payload_body = {"cinfo": inner}
        try:
            response = None
            endpoint_unavailable = False
            for attempt in (1, 2):
                response = session.post(endpoint, data=json.dumps(payload_body), headers=headers, timeout=20)
                content_type = response.headers.get("Content-Type", "(missing)") if hasattr(response, "headers") else "(missing)"
                body_preview = str(getattr(response, "text", "") or "")[:120].replace("\r", " ").replace("\n", " ")
                if response.status_code == 200:
                    try:
                        payload = response.json()
                        break
                    except Exception as exc:
                        redirect_chain = [
                            {
                                "status": getattr(prior, "status_code", None),
                                "url": getattr(prior, "url", ""),
                                "location": getattr(getattr(prior, "headers", {}), "get", lambda *_: "")("Location", ""),
                            }
                            for prior in (getattr(response, "history", []) or [])
                        ]
                        print(
                            f"[SECTOR][NIFTYINDICES] NON_JSON index={official_index_name} "
                            f"attempt={attempt}/2 status={response.status_code} "
                            f"requested_url={endpoint!r} final_url={getattr(response, 'url', endpoint)!r} "
                            f"redirects={redirect_chain!r} content_type={content_type!r} "
                            f"preview={body_preview!r} error={type(exc).__name__}"
                        )
                        # A redirect of the JSON endpoint to the site's HTML
                        # ReturnUrl landing page is a service-wide outage, not an
                        # index-specific failure. Stop retrying all remaining indices.
                        if "text/html" in content_type.lower() and "ReturnUrl=" in str(getattr(response, "url", "")):
                            endpoint_unavailable = True
                            break
                else:
                    print(
                        f"[SECTOR][NIFTYINDICES] HTTP {response.status_code} "
                        f"index={official_index_name} attempt={attempt}/2 "
                        f"content_type={content_type!r} preview={body_preview!r}"
                    )
                if attempt == 1:
                    # Retry once after refreshing the official page session when
                    # the endpoint returned an HTTP error or non-JSON HTML.
                    bootstrap_session("retry-" + official_index_name)
            else:
                continue

            if endpoint_unavailable:
                service_unavailable = True
                print(
                    "[SECTOR][NIFTYINDICES] SERVICE_UNAVAILABLE: official JSON endpoint "
                    "redirected to HTML ReturnUrl page; stopping remaining index retries."
                )
                break

            raw = payload.get("d") if isinstance(payload, dict) else None
            if isinstance(raw, str):
                try:
                    data = json.loads(raw)
                except Exception as exc:
                    print(f"[SECTOR][NIFTYINDICES] INVALID_JSON_PAYLOAD index={official_index_name}: {type(exc).__name__}")
                    data = []
            else:
                data = raw
            if not isinstance(data, list) or not data:
                print(f"[SECTOR][NIFTYINDICES] NO_DATA index={official_index_name} date={asof.date()}")
                continue
            accepted = 0
            for item in data:
                if not isinstance(item, dict):
                    continue
                raw_date = item.get("HistoricalDate") or item.get("Date") or item.get("date")
                raw_close = item.get("CLOSE") or item.get("Close") or item.get("close")
                parsed_date = pd.to_datetime(raw_date, errors="coerce", dayfirst=True)
                close = pd.to_numeric(raw_close, errors="coerce")
                if pd.isna(parsed_date) or pd.isna(close) or float(close) <= 0:
                    continue
                parsed_date = pd.Timestamp(parsed_date).normalize()
                if parsed_date > asof or parsed_date < asof - pd.Timedelta(days=75):
                    continue
                date_text = parsed_date.strftime("%Y-%m-%d")
                rows.append({"Date": date_text, "Sector": sector, "Close": float(close)})
                accepted += 1
                if parsed_date == asof:
                    exact_sectors.add(sector)
            sector_dates = {pd.Timestamp(r["Date"]).date() for r in rows if r["Sector"] == sector}
            print(
                f"[SECTOR][NIFTYINDICES] index={official_index_name} "
                f"accepted_rows={accepted} exact_date={asof.date() in sector_dates}"
            )
        except Exception as exc:
            print(f"[SECTOR][NIFTYINDICES] REQUEST_ERROR index={official_index_name}: {type(exc).__name__}: {exc}")
        if service_unavailable:
            break
        time.sleep(0.1)

    # Deduplicate exact date/index rows returned by the official service.
    deduped = {(r["Date"], r["Sector"]): r["Close"] for r in rows}
    output = [{"Date": d, "Sector": sec, "Close": close} for (d, sec), close in deduped.items()]
    print(f"[SECTOR][NIFTYINDICES] fallback rows={len(output)} exact_date_sectors={len(exact_sectors)}/{len(SECTOR_INDICES)}")
    return output, len(exact_sectors)




# Official NSE equity quote classification for shortlisted stocks that are not
# constituents of one of the tracked sector indices. This is a conservative
# bridge: only explicit NSE sector labels with a corresponding tracked sector
# benchmark are mapped. Unmatched labels remain unmapped/WAIT_FOR_DATA.
NIFTY500_CONSTITUENTS_URL = "https://www.niftyindices.com/IndexConstituent/ind_nifty500list.csv"

# Exact official Industry labels -> tracked sector benchmark. This is a
# conservative taxonomy bridge, not a claim that every mapped stock is itself
# a constituent of that sector index. Unknown/ambiguous labels stay unmapped.
INDUSTRY_TO_TRACKED_INDEX = {
    "AUTO COMPONENTS": ("Nifty Auto", "NIFTY AUTO"),
    "AUTOMOBILES": ("Nifty Auto", "NIFTY AUTO"),
    "AUTOMOBILE AND AUTO COMPONENTS": ("Nifty Auto", "NIFTY AUTO"),
    "BANKS": ("Nifty Bank", "NIFTY BANK"),
    "PRIVATE BANKS": ("Nifty Private Bank", "NIFTY PRIVATE BANK"),
    "PSU BANKS": ("Nifty PSU Bank", "NIFTY PSU BANK"),
    "FINANCE": ("Nifty Financial Services", "NIFTY FINANCIAL SERVICES"),
    "FINANCIAL SERVICES": ("Nifty Financial Services", "NIFTY FINANCIAL SERVICES"),
    "NBFC": ("Nifty Financial Services", "NIFTY FINANCIAL SERVICES"),
    "INSURANCE": ("Nifty Insurance", "NIFTY INSURANCE"),
    "FAST MOVING CONSUMER GOODS": ("Nifty FMCG", "NIFTY FMCG"),
    "FMCG": ("Nifty FMCG", "NIFTY FMCG"),
    "IT - SOFTWARE": ("Nifty IT", "NIFTY IT"),
    "INFORMATION TECHNOLOGY": ("Nifty IT", "NIFTY IT"),
    "MEDIA": ("Nifty Media", "NIFTY MEDIA"),
    "MEDIA ENTERTAINMENT AND PUBLICATION": ("Nifty Media", "NIFTY MEDIA"),
    "METALS AND MINING": ("Nifty Metal", "NIFTY METAL"),
    "METALS & MINING": ("Nifty Metal", "NIFTY METAL"),
    "PHARMACEUTICALS": ("Nifty Pharma", "NIFTY PHARMA"),
    "PHARMACEUTICALS AND BIOTECHNOLOGY": ("Nifty Pharma", "NIFTY PHARMA"),
    "REALTY": ("Nifty Realty", "NIFTY REALTY"),
    "CONSUMER DURABLES": ("Nifty Consumer Durables", "NIFTY CONSUMER DURABLES"),
    "OIL GAS AND CONSUMABLE FUELS": ("Nifty Oil and Gas", "NIFTY OIL & GAS"),
    "OIL, GAS AND CONSUMABLE FUELS": ("Nifty Oil and Gas", "NIFTY OIL & GAS"),
    "HEALTHCARE": ("Nifty Healthcare", "NIFTY HEALTHCARE"),
    "CAPITAL GOODS": ("Nifty Capital Goods", "NIFTY CAPITAL GOODS"),
    "CHEMICALS": ("Nifty Chemicals", "NIFTY CHEMICALS"),
    "CHEMICALS AND PETROCHEMICALS": ("Nifty Chemicals", "NIFTY CHEMICALS"),
    "POWER": ("Nifty Power", "NIFTY POWER"),
    "TELECOMMUNICATION": ("Nifty Telecommunications", "NIFTY TELECOMMUNICATIONS"),
    "TELECOMMUNICATIONS": ("Nifty Telecommunications", "NIFTY TELECOMMUNICATIONS"),
    "CONSUMER SERVICES": ("Nifty Consumer Services", "NIFTY CONSUMER SERVICES"),
    # NSE official Basic Industry labels that map directly to tracked sectors.
    "RETAILING": ("Nifty Consumer Services", "NIFTY CONSUMER SERVICES"),
    # Official NSE Indices classification structure places these Basic Industries
    # under the named sectors; use the matching tracked Nifty sector benchmark.
    "OTHER AGRICULTURAL PRODUCTS": ("Nifty FMCG", "NIFTY FMCG"),
    # These exact NSE Basic Industry/Industry labels map to official Nifty
    # benchmarks whose methodologies explicitly cover the relevant activity.
    "TEXTILES AND APPARELS": ("Nifty Non-Cyclical Consumer", "NIFTY NON-CYCLICAL CONSUMER"),
    "OTHER TEXTILE PRODUCTS": ("Nifty Non-Cyclical Consumer", "NIFTY NON-CYCLICAL CONSUMER"),
    "TRANSPORT SERVICES": ("Nifty Transportation and Logistics", "NIFTY TRANSPORTATION AND LOGISTICS"),
    "LOGISTICS SOLUTION PROVIDER": ("Nifty Transportation and Logistics", "NIFTY TRANSPORTATION AND LOGISTICS"),
    "CIVIL CONSTRUCTION": ("Nifty Construction", "NIFTY CONSTRUCTION"),
    "CONSTRUCTION AND ENGINEERING": ("Nifty Construction", "NIFTY CONSTRUCTION"),
    "CERAMICS": ("Nifty Consumer Durables", "NIFTY CONSUMER DURABLES"),
    "GRANITES & MARBLES": ("Nifty Consumer Durables", "NIFTY CONSUMER DURABLES"),
    "GRANITES AND MARBLES": ("Nifty Consumer Durables", "NIFTY CONSUMER DURABLES"),
    "SERVICES": ("Nifty Consumer Services", "NIFTY CONSUMER SERVICES"),
    "HEALTHCARE SERVICES": ("Nifty Healthcare", "NIFTY HEALTHCARE"),
    "COMMERCE": ("Nifty Consumer Services", "NIFTY CONSUMER SERVICES"),
}


def _download_nifty500_industries(session: requests.Session) -> dict[str, str]:
    """Read official Nifty 500 Symbol/Industry classification; reject HTML/bad schemas."""
    try:
        response = session.get(NIFTY500_CONSTITUENTS_URL, headers=HEADERS, timeout=20)
        response.raise_for_status()
        content = response.content or b""
        if not content or b"<html" in content[:1500].lower() or b"<!doctype html" in content[:1500].lower():
            print("[SECTOR] Nifty 500 industry fallback unavailable: non-CSV response")
            return {}
        frame = pd.read_csv(BytesIO(content))
        cols = {str(c).strip().casefold(): c for c in frame.columns}
        symbol_col = next((cols[k] for k in ("symbol", "ticker", "ticker symbol") if k in cols), None)
        industry_col = next((cols[k] for k in ("industry", "basic industry") if k in cols), None)
        if symbol_col is None or industry_col is None:
            print(f"[SECTOR] Nifty 500 industry fallback schema missing Symbol/Industry: {list(frame.columns)}")
            return {}
        result = {}
        for _, row in frame[[symbol_col, industry_col]].dropna().iterrows():
            symbol = _clean_symbol(row[symbol_col])
            industry = _normalise_name(row[industry_col])
            if symbol and industry:
                result[symbol] = industry
        print(f"[SECTOR] Official Nifty 500 industry classifications loaded: {len(result)} symbols")
        return result
    except Exception as exc:
        print(f"[SECTOR] Nifty 500 industry fallback unavailable: {exc}")
        return {}


# Official NSE list of securities available for trading in ETF segment.
# ETFs are not ordinary operating companies and must not receive a company-sector
# mapping from the quote/industry fallback. Their underlying index is handled
# separately only when a verified scheme-to-index mapping is available.
NSE_ETF_SECURITIES_URL = "https://nsearchives.nseindia.com/content/equities/eq_etfseclist.csv"

# Reviewed ETF scheme-to-benchmark evidence. Never infer an ETF benchmark from
# its ticker alone. Only ETFs whose verified underlying benchmark is one of the
# tracked Nifty sector indices may be mapped into sector strength.
VERIFIED_ETF_UNDERLYING_INDEX = {
    "BANKADD": {
        "sector": "Nifty Bank",
        "index_symbol": "NIFTY BANK",
        "status": "ETF_UNDERLYING_INDEX_VERIFIED",
        "reason": (
            "Verified DSP Nifty Bank ETF; official DSP scheme page states the underlying index is "
            "Nifty Bank Index. Official source: "
            "https://www.dspim.com/invest/mutual-fund-schemes/exchange-traded-funds/nifty-bank-etf/dsnbe-direct-growth"
        ),
    },
    "PSUBANKADD": {
        "sector": "Nifty PSU Bank",
        "index_symbol": "NIFTY PSU BANK",
        "status": "ETF_UNDERLYING_INDEX_VERIFIED",
        "reason": (
            "Verified DSP Nifty PSU Bank ETF; the official DSP scheme page states the scheme tracks "
            "the Nifty PSU Bank Index and identifies NSE symbol PSUBANKADD. Official source: "
            "https://www.dspim.com/invest/mutual-fund-schemes/exchange-traded-funds/nifty-psu-bank-etf/dpsub-direct-growth"
        ),
    },
}
VERIFIED_ETF_UNSUPPORTED = {
    "INSUREIETF": (
        "ETF_UNDERLYING_INDEX_UNSUPPORTED",
        "Official NSE listing identifies ICICI Prudential BSE Insurance ETF; this module tracks "
        "Nifty sector indices and has no verified BSE Insurance index history. Do not map it to "
        "Nifty Insurance. Official NSE quote: "
        "https://www.nseindia.com/get-quote/equity/INSUREIETF/ICICI-Prudential-BSE-Insurance-ETF",
    ),
    "AONELIQUID": (
        "ETF_UNDERLYING_INDEX_UNSUPPORTED",
        "Official Angel One AMC product note identifies Angel One Nifty 1D Rate Liquid ETF and "
        "Nifty 1D Rate Index as its benchmark. This is a liquid/rate benchmark, not a tracked Nifty "
        "sector index, so it must not be mapped to a company sector. Official source: "
        "https://cms.angelonemf.com/amc-cms/wp-content/uploads/formidable/23/Product-Note-Angel-One-Nifty-1D-Rate-Liquid-ETF-Growth-Dec-2025.pdf",
    ),
    "HDFCBSE500": (
        "ETF_UNDERLYING_INDEX_UNSUPPORTED",
        "Official HDFC AMC scheme page identifies HDFCBSE500 as tracking the BSE 500 Index (TRI). "
        "This module stores Nifty sector index history and has no BSE 500 index history, so do not "
        "assign this ETF to an arbitrary Nifty sector. Official source: "
        "https://www.hdfcfund.com/explore/mutual-funds/hdfc-bse-500-etf/regular",
    ),
    "VALUE": (
        "ETF_UNDERLYING_INDEX_UNSUPPORTED",
        "Official Mirae Asset scheme documents identify VALUE as Mirae Asset Nifty 500 Value 50 ETF, "
        "tracking the Nifty 500 Value 50 Total Return Index. This is a broad-market factor index, "
        "not one of this module's tracked Nifty sector indices; do not assign it to a sector. "
        "Official source: "
        "https://nsearchives.nseindia.com/corporate/MIRAEAMC_10042026161745_HalfYearlyPortfolio.pdf",
    ),
    "DIVIDEND": (
        "ETF_UNDERLYING_INDEX_UNSUPPORTED",
        "Official Mirae Asset portfolio statement identifies DIVIDEND as Mirae Asset BSE 500 Dividend "
        "Leaders 50 ETF, tracking the BSE 500 Dividend Leaders 50 Total Return Index. This module "
        "stores Nifty sector index history and has no matching BSE sector benchmark history; do not "
        "assign it to an arbitrary Nifty sector. Official source: "
        "https://nsearchives.nseindia.com/corporate/MIRAEAMC_09042026145504_Monthlyportfolio.pdf",
    ),
}


def _download_official_etf_symbols(session: requests.Session) -> set[str]:
    """Return symbols in NSE's official ETF securities CSV; fail closed on bad data."""
    try:
        response = session.get(
            NSE_ETF_SECURITIES_URL,
            headers={**HEADERS, "Referer": "https://www.nseindia.com/static/market-data/securities-available-for-trading"},
            timeout=20,
        )
        response.raise_for_status()
        content = response.content or b""
        if not content or b"<html" in content[:1500].lower() or b"<!doctype html" in content[:1500].lower():
            print("[SECTOR] Official ETF list unavailable: non-CSV response")
            return set()
        frame = pd.read_csv(BytesIO(content))
        cols = {str(c).strip().casefold(): c for c in frame.columns}
        symbol_col = next((cols[k] for k in ("symbol", "trading symbol", "ticker", "ticker symbol") if k in cols), None)
        if symbol_col is None:
            print(f"[SECTOR] Official ETF list schema missing Symbol column: {list(frame.columns)}")
            return set()
        symbols = {_clean_symbol(value) for value in frame[symbol_col].tolist()} - {""}
        print(f"[SECTOR] Official NSE ETF symbols loaded: {len(symbols)}")
        return symbols
    except Exception as exc:
        print(f"[SECTOR] Official ETF list unavailable: {exc}")
        return set()


NSE_QUOTE_URL = "https://www.nseindia.com/api/quote-equity"

# Keys are normalized NSE Indices classification "sector" labels.
# Values are the exact Sector labels used by SECTOR_INDICES / sector_history.
OFFICIAL_SECTOR_TO_TRACKED_INDEX = {
    "AUTO": ("Nifty Auto", "NIFTY AUTO"),
    "AUTOMOBILES": ("Nifty Auto", "NIFTY AUTO"),
    "BANKS": ("Nifty Bank", "NIFTY BANK"),
    "FINANCIAL SERVICES": ("Nifty Financial Services", "NIFTY FINANCIAL SERVICES"),
    "CONSUMER DURABLES": ("Nifty Consumer Durables", "NIFTY CONSUMER DURABLES"),
    "FAST MOVING CONSUMER GOODS": ("Nifty FMCG", "NIFTY FMCG"),
    "FMCG": ("Nifty FMCG", "NIFTY FMCG"),
    "INFORMATION TECHNOLOGY": ("Nifty IT", "NIFTY IT"),
    "IT": ("Nifty IT", "NIFTY IT"),
    "MEDIA": ("Nifty Media", "NIFTY MEDIA"),
    "MEDIA ENTERTAINMENT AND PUBLICATION": ("Nifty Media", "NIFTY MEDIA"),
    "METALS AND MINING": ("Nifty Metal", "NIFTY METAL"),
    "METAL": ("Nifty Metal", "NIFTY METAL"),
    "PHARMACEUTICALS": ("Nifty Pharma", "NIFTY PHARMA"),
    "PHARMACEUTICALS AND BIOTECHNOLOGY": ("Nifty Pharma", "NIFTY PHARMA"),
    "HEALTHCARE": ("Nifty Healthcare", "NIFTY HEALTHCARE"),
    "PSU BANKS": ("Nifty PSU Bank", "NIFTY PSU BANK"),
    "REALTY": ("Nifty Realty", "NIFTY REALTY"),
    "CONSUMER SERVICES": ("Nifty Consumer Services", "NIFTY CONSUMER SERVICES"),
    "TELECOMMUNICATION": ("Nifty Telecommunications", "NIFTY TELECOMMUNICATIONS"),
    "TELECOMMUNICATIONS": ("Nifty Telecommunications", "NIFTY TELECOMMUNICATIONS"),
    "TEXTILES": ("Nifty Non-Cyclical Consumer", "NIFTY NON-CYCLICAL CONSUMER"),
    "CONSTRUCTION": ("Nifty Construction", "NIFTY CONSTRUCTION"),
    "CAPITAL GOODS": ("Nifty Capital Goods", "NIFTY CAPITAL GOODS"),
    "CHEMICALS": ("Nifty Chemicals", "NIFTY CHEMICALS"),
    "POWER": ("Nifty Power", "NIFTY POWER"),
    "OIL GAS AND CONSUMABLE FUELS": ("Nifty Oil and Gas", "NIFTY OIL & GAS"),
    "OIL AND GAS": ("Nifty Oil and Gas", "NIFTY OIL & GAS"),
    "INSURANCE": ("Nifty Insurance", "NIFTY INSURANCE"),
    "PRIVATE BANKS": ("Nifty Private Bank", "NIFTY PRIVATE BANK"),
    "SERVICES": ("Nifty Consumer Services", "NIFTY CONSUMER SERVICES"),
    "HEALTHCARE SERVICES": ("Nifty Healthcare", "NIFTY HEALTHCARE"),
    "COMMERCE": ("Nifty Consumer Services", "NIFTY CONSUMER SERVICES"),
}


def _warm_nse_session(session: requests.Session) -> None:
    """Warm each NSE session once before using its JSON quote endpoint."""
    if getattr(session, "_v8_nse_session_warmed", False):
        return
    for url in (
        "https://www.nseindia.com/",
        "https://www.nseindia.com/market-data/live-equity-market",
    ):
        try:
            response = session.get(url, headers=NSE_HEADERS, timeout=12)
            print(f"[SECTOR] NSE session warm-up: {url} -> HTTP {response.status_code}")
            if response.status_code == 200:
                # One successful page response is sufficient to seed NSE cookies.
                try:
                    setattr(session, "_v8_nse_session_warmed", True)
                except Exception:
                    pass
                break
        except Exception as exc:
            print(f"[SECTOR] NSE session warm-up failed for {url}: {exc}")


class _NSEVisibleTextParser(HTMLParser):
    """Extract visible text from the official NSE quote page without extra deps."""
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []

    def handle_data(self, data: str) -> None:
        value = " ".join((data or "").split())
        if value:
            self.parts.append(value)


def _nse_quote_page_basic_industry(session: requests.Session, symbol: str) -> str:
    """Fetch Basic Industry from an official NSE quote page using supported routes.

    NSE's old singular URL /get-quote/equity/SYMBOL returns 404 for symbols
    whose canonical quote page includes a company slug. Try the current plural
    query route first, then the canonical symbol/company route for the targeted
    symbols. Only an explicit Basic Industry label is returned.
    """
    headers = {
        **NSE_HEADERS,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Referer": "https://www.nseindia.com/market-data/live-equity-market",
    }
    urls: list[tuple[str, dict[str, str] | None]] = [
        ("https://www.nseindia.com/get-quotes/equity", {"symbol": symbol}),
    ]
    quote_slugs = {
        "SPENCERS": "Spencer's-Retail-Limited",
        "BEDMUTHA": "Bedmutha-Industries-Limited",
        "MODINATUR": "Modi-Naturals-Limited",
        "JKIPL": "Jinkushal-Industries-Limited",
        "AROGRANITE": "Aro-Granite-Industries-Limited",
        "SINGERIND": "Singer-India-Limited",
        "ACGL": "Automotive-Stampings-and-Assemblies-Limited",
        "TAMBOLIIN": "Tamboli-Industries-Limited",
        "SHREERAMA": "Shree-Rama-Multi-Tech-Limited",
        "PRISMX": "Prismx-Global-Ventures-Limited",
    }
    slug = quote_slugs.get(_clean_symbol(symbol))
    if slug:
        urls.append((f"https://www.nseindia.com/get-quote/equity/{_clean_symbol(symbol)}/{slug}", None))

    for url, params in urls:
        try:
            response = session.get(url, params=params, headers=headers, timeout=18)
            print(f"[SECTOR] NSE quote page {symbol}: HTTP {response.status_code} route={url}")
            if response.status_code != 200:
                continue
            body = response.text or ""
            if not body:
                continue
            parser = _NSEVisibleTextParser()
            parser.feed(body)
            text = unescape(" ".join(parser.parts))
            match = re.search(
                r"\bBasic Industry\s+(.+?)\s+(?:Corporate Announcements|Trading Window|Annual Reports|Financial Result|Peer Comparison)\b",
                text,
                flags=re.I,
            )
            if not match:
                print(f"[SECTOR] NSE quote page {symbol}: Basic Industry label not found on this route")
                continue
            value = " ".join(match.group(1).split()).strip(" :-")
            if not value or value.casefold() in {"-", "na", "n/a", "undefined"}:
                continue
            print(f"[SECTOR] NSE official Basic Industry {symbol}: {value}")
            return value
        except Exception as exc:
            print(f"[SECTOR] NSE quote page fallback unavailable for {symbol}: {type(exc).__name__}: {exc}")
    return ""


NSE_NEXT_QUOTE_URL = "https://www.nseindia.com/api/NextApi/apiClient/GetQuoteApi"

# Successful official NSE quote classifications are stable reference data. Reuse
# them for at most 24 hours across EOD/premarket runs; never cache failures or
# empty classifications. This cache only avoids repeat HTTP requests and does
# not change the exact-label mapping rules below.
NSE_QUOTE_CLASSIFICATION_CACHE_DIR = Path("data") / "cache" / "sector_quote_classifications"
NSE_QUOTE_CLASSIFICATION_CACHE_TTL_SECONDS = 24 * 60 * 60
NSE_QUOTE_CLASSIFICATION_CACHE_SCHEMA_VERSION = 1


def _nse_quote_classification_cache_path(symbol: str) -> Path:
    safe_symbol = re.sub(r"[^A-Z0-9_-]+", "_", _clean_symbol(symbol))
    return NSE_QUOTE_CLASSIFICATION_CACHE_DIR / f"{safe_symbol}.json"


def _load_nse_quote_classification_cache(symbol: str, now_epoch: float | None = None) -> dict[str, str] | None:
    """Load a fresh, symbol-bound cache record; invalid/stale records are misses."""
    symbol = _clean_symbol(symbol)
    if not symbol:
        return None
    path = _nse_quote_classification_cache_path(symbol)
    try:
        record = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(record, dict):
            raise ValueError("cache root is not an object")
        if record.get("schema_version") != NSE_QUOTE_CLASSIFICATION_CACHE_SCHEMA_VERSION:
            raise ValueError("unsupported cache schema")
        if _clean_symbol(record.get("symbol")) != symbol:
            raise ValueError("symbol mismatch")
        if record.get("source") != "NSE_OFFICIAL_QUOTE_CLASSIFICATION":
            raise ValueError("untrusted classification source")
        fetched_at = float(record.get("fetched_at_epoch"))
        now = time.time() if now_epoch is None else float(now_epoch)
        age = now - fetched_at
        if age < 0 or age > NSE_QUOTE_CLASSIFICATION_CACHE_TTL_SECONDS:
            print(f"[SECTOR] NSE classification CACHE_EXPIRED {symbol}: age_hours={max(age, 0) / 3600:.1f}")
            return None
        raw = record.get("classification")
        if not isinstance(raw, dict):
            raise ValueError("classification is not an object")
        fields = ("macro", "sector", "industry", "basicIndustry")
        result = {key: str(raw.get(key) or "").strip() for key in fields}
        if not any(result.values()):
            raise ValueError("empty classification")
        print(f"[SECTOR] NSE classification CACHE_HIT {symbol}: age_hours={age / 3600:.1f}")
        return result
    except FileNotFoundError:
        return None
    except Exception as exc:
        print(f"[SECTOR] NSE classification CACHE_INVALID {symbol}: {type(exc).__name__}: {exc}")
        return None


def _save_nse_quote_classification_cache(symbol: str, classification: dict[str, str], now_epoch: float | None = None) -> bool:
    """Atomically persist only non-empty official classification responses."""
    symbol = _clean_symbol(symbol)
    fields = ("macro", "sector", "industry", "basicIndustry")
    if not symbol or not isinstance(classification, dict):
        return False
    normalized = {key: str(classification.get(key) or "").strip() for key in fields}
    if not any(normalized.values()):
        return False
    record = {
        "schema_version": NSE_QUOTE_CLASSIFICATION_CACHE_SCHEMA_VERSION,
        "symbol": symbol,
        "source": "NSE_OFFICIAL_QUOTE_CLASSIFICATION",
        "fetched_at_epoch": time.time() if now_epoch is None else float(now_epoch),
        "classification": normalized,
    }
    path = _nse_quote_classification_cache_path(symbol)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(".json.tmp")
        temporary.write_text(json.dumps(record, sort_keys=True), encoding="utf-8")
        temporary.replace(path)
        return True
    except Exception as exc:
        print(f"[SECTOR] NSE classification CACHE_WRITE_ERROR {symbol}: {type(exc).__name__}: {exc}")
        return False



def _classification_from_nse_payload(payload: dict[str, Any]) -> dict[str, str]:
    """Normalize classification fields from current or legacy NSE quote JSON."""
    info = payload.get("industryInfo")
    if isinstance(info, dict):
        return {
            "macro": str(info.get("macro") or "").strip(),
            "sector": str(info.get("sector") or "").strip(),
            "industry": str(info.get("industry") or "").strip(),
            "basicIndustry": str(info.get("basicIndustry") or "").strip(),
        }

    # Current NSE quote backend reshapes company data under equityResponse[0].secInfo.
    rows = payload.get("equityResponse")
    if isinstance(rows, list) and rows and isinstance(rows[0], dict):
        info = rows[0].get("secInfo") or {}
        if isinstance(info, dict):
            return {
                "macro": str(info.get("macro") or "").strip(),
                "sector": str(info.get("sector") or "").strip(),
                "industry": str(info.get("industryInfo") or info.get("industry") or "").strip(),
                "basicIndustry": str(info.get("basicIndustry") or "").strip(),
            }
    return {"macro": "", "sector": "", "industry": "", "basicIndustry": ""}


def _fetch_nse_quote_industry_classification(session: requests.Session, symbol: str) -> dict[str, str]:
    """Fetch classification from the current NSE quote backend, then legacy API/page.

    The legacy /api/quote-equity endpoint has been returning HTTP 403. Current
    NSE quote clients use GetQuoteApi?functionName=getSymbolData and read the
    company classification from equityResponse[0].secInfo. Only explicit NSE
    classification values are returned; unknowns remain unavailable.
    """
    symbol = _clean_symbol(symbol)
    current_url = NSE_NEXT_QUOTE_URL
    current_headers = {
        **NSE_HEADERS,
        "Accept": "application/json, text/plain, */*",
        "Referer": f"https://www.nseindia.com/get-quotes/equity?symbol={symbol}",
    }
    current_params = {
        "functionName": "getSymbolData",
        "marketType": "N",
        "series": "EQ",
        "symbol": symbol,
    }
    last_error = "no response"

    # Warm the same NSE session before the current quote endpoint; do not rely
    # on the legacy endpoint's response shape.
    _warm_nse_session(session)
    for attempt in range(1, 3):
        try:
            response = session.get(current_url, params=current_params, headers=current_headers, timeout=20)
            if response.status_code == 200:
                payload = response.json()
                result = _classification_from_nse_payload(payload if isinstance(payload, dict) else {})
                if any(result.values()):
                    print(f"[SECTOR] NSE current quote classification {symbol}: sector='{result['sector']}', basicIndustry='{result['basicIndustry']}'")
                    return result
                last_error = "current GetQuoteApi response had no secInfo classification fields"
            else:
                last_error = f"current GetQuoteApi HTTP {response.status_code}"
            print(f"[SECTOR] NSE current quote {symbol}: {last_error} (attempt {attempt}/2)")
            if response.status_code not in {403, 429, 500, 502, 503, 504}:
                break
            time.sleep(0.8 * attempt)
        except Exception as exc:
            last_error = f"{type(exc).__name__}: {exc}"
            print(f"[SECTOR] NSE current quote {symbol} request failed (attempt {attempt}/2): {last_error}")
            time.sleep(0.5 * attempt)

    # Retain legacy route as a fallback for deployments where it still works.
    headers = {**NSE_HEADERS, "Referer": f"https://www.nseindia.com/get-quotes/equity?symbol={symbol}"}
    try:
        response = session.get(NSE_QUOTE_URL, params={"symbol": symbol}, headers=headers, timeout=18)
        if response.status_code == 200:
            result = _classification_from_nse_payload(response.json())
            if any(result.values()):
                return result
        else:
            print(f"[SECTOR] NSE legacy quote {symbol}: HTTP {response.status_code}")
    except Exception as exc:
        print(f"[SECTOR] NSE legacy quote {symbol} failed: {type(exc).__name__}: {exc}")

    basic_industry = _nse_quote_page_basic_industry(session, symbol)
    if basic_industry:
        return {"macro": "", "sector": "", "industry": "", "basicIndustry": basic_industry}
    raise requests.RequestException(
        f"NSE current quote, legacy quote, and quote-page extraction unavailable for {symbol}; last error: {last_error}"
    )



def _nse_quote_industry_classification(session: requests.Session, symbol: str) -> dict[str, str]:
    """Return a fresh cached official classification or fetch and cache a valid response."""
    symbol = _clean_symbol(symbol)
    cached = _load_nse_quote_classification_cache(symbol)
    if cached is not None:
        return cached
    result = _fetch_nse_quote_industry_classification(session, symbol)
    # The fetch helper can return only explicit official NSE classification fields.
    # Save only non-empty successful results; exceptions and empty payloads remain misses.
    _save_nse_quote_classification_cache(symbol, result)
    return result


def _targeted_shortlist_mappings(
    candidate_symbols: list[str],
    existing_mapping_by_symbol: dict[str, dict[str, str]],
    nifty500_industries: dict[str, str],
    asof: pd.Timestamp,
    nse_classifications: dict[str, dict[str, str]] | None = None,
    etf_symbols: set[str] | None = None,
) -> list[dict[str, str]]:
    """Map shortlist symbols using official index membership, NSE quote sector,
    or an exact official Nifty 500 Industry-to-benchmark rule.

    No sector is inferred from a ticker/company name. Unknown labels remain
    WAIT_FOR_DATA and never become PASS.
    """
    nse_classifications = nse_classifications or {}
    etf_symbols = {_clean_symbol(symbol) for symbol in (etf_symbols or set())} - {""}
    audit_rows: list[dict[str, str]] = []
    mapping_rows: list[dict[str, str]] = []
    seen: set[str] = set()

    for raw_symbol in candidate_symbols:
        symbol = _clean_symbol(raw_symbol)
        if not symbol or symbol in seen:
            continue
        seen.add(symbol)

        existing = existing_mapping_by_symbol.get(symbol)
        industry = nifty500_industries.get(symbol, "")
        nse_info = nse_classifications.get(symbol, {})
        macro = _normalise_name(nse_info.get("macro", ""))
        nse_sector = _normalise_name(nse_info.get("sector", ""))
        nse_industry = _normalise_name(nse_info.get("industry", ""))
        basic_industry = _normalise_name(nse_info.get("basicIndustry", ""))

        # ETFs need scheme/underlying-index evidence, not company-industry mapping.
        if symbol in etf_symbols and symbol in VERIFIED_ETF_UNDERLYING_INDEX:
            reviewed = VERIFIED_ETF_UNDERLYING_INDEX[symbol]
            sector, index_symbol = reviewed["sector"], reviewed["index_symbol"]
            status, reason = reviewed["status"], reviewed["reason"]
            mapping_rows.append({
                "TckrSymb": symbol, "Sector": sector,
                "SectorIndexSymbol": index_symbol,
            })
            print(f"[SECTOR] ETF benchmark verified {symbol}: {sector} ({index_symbol})")
        elif symbol in etf_symbols and symbol in VERIFIED_ETF_UNSUPPORTED:
            status, reason = VERIFIED_ETF_UNSUPPORTED[symbol]
            sector, index_symbol = "", ""
            print(f"[SECTOR] ETF benchmark unsupported {symbol}: {reason}")
        elif symbol in etf_symbols:
            sector, index_symbol = "", ""
            status = "ETF_UNDERLYING_INDEX_REQUIRED"
            reason = (
                "Symbol appears in the official NSE ETF securities list; ordinary company-sector "
                "mapping skipped until a verified scheme-to-underlying-index mapping is available"
            )
        # Official tracked-index membership is the strongest mapping evidence for equities.
        elif existing:
            sector = existing.get("Sector", "")
            index_symbol = existing.get("SectorIndexSymbol", "")
            status = "INDEX_CONSTITUENT"
            reason = "Mapped from official tracked-sector index constituent CSV"
        else:
            official_sector_mapping = OFFICIAL_SECTOR_TO_TRACKED_INDEX.get(nse_sector)

            # Use exact official classification labels in a conservative order.
            # The previous implementation ignored NSE's own `industry` and
            # `basicIndustry` fields and only checked the Nifty 500 `Industry`
            # value. That left valid official classifications unmapped whenever
            # the symbol was outside Nifty 500 or the Nifty 500 file was stale.
            industry_mapping = None
            industry_mapping_source = ""
            for source_name, source_value in (
                ("NSE industry", nse_industry),
                ("NSE basicIndustry", basic_industry),
                ("Nifty 500 Industry", industry),
            ):
                candidate_mapping = INDUSTRY_TO_TRACKED_INDEX.get(source_value)
                if candidate_mapping:
                    industry_mapping = candidate_mapping
                    industry_mapping_source = source_name
                    break

            # A specific industry/basic-industry classification is more precise
            # than the broad NSE sector label (e.g. SERVICES -> logistics).
            prefer_industry = bool(industry_mapping) and nse_sector in {"", "SERVICES"}
            if official_sector_mapping and not prefer_industry:
                sector, index_symbol = official_sector_mapping
                status = "OFFICIAL_NSE_SECTOR_MAPPED"
                reason = (
                    f"Official NSE quote sector='{nse_sector}' mapped to tracked benchmark; "
                    f"macro='{macro}', industry='{nse_industry}', basicIndustry='{basic_industry}'"
                )
                mapping_rows.append({
                    "TckrSymb": symbol, "Sector": sector,
                    "SectorIndexSymbol": index_symbol,
                })
                print(f"[SECTOR] Candidate classification {symbol}: {sector} via official NSE sector='{nse_sector}'")
            elif industry_mapping:
                sector, index_symbol = industry_mapping
                status = {
                    "NSE industry": "OFFICIAL_NSE_INDUSTRY_MAPPED",
                    "NSE basicIndustry": "OFFICIAL_NSE_BASIC_INDUSTRY_MAPPED",
                    "Nifty 500 Industry": "OFFICIAL_NIFTY500_INDUSTRY_MAPPED",
                }.get(industry_mapping_source, "OFFICIAL_INDUSTRY_MAPPED")
                source_value = {
                    "NSE industry": nse_industry,
                    "NSE basicIndustry": basic_industry,
                    "Nifty 500 Industry": industry,
                }.get(industry_mapping_source, industry)
                reason = (
                    f"Official {industry_mapping_source}='{source_value}' mapped by exact taxonomy "
                    "rule to tracked benchmark"
                )
                mapping_rows.append({
                    "TckrSymb": symbol, "Sector": sector,
                    "SectorIndexSymbol": index_symbol,
                })
                print(f"[SECTOR] Candidate classification {symbol}: {sector} via {industry_mapping_source}='{source_value}'")
            elif official_sector_mapping:
                sector, index_symbol = official_sector_mapping
                status = "OFFICIAL_NSE_SECTOR_MAPPED"
                reason = (
                    f"Official NSE sector='{nse_sector}' mapped to tracked benchmark; "
                    f"macro='{macro}', industry='{nse_industry}', basicIndustry='{basic_industry}'"
                )
                mapping_rows.append({
                    "TckrSymb": symbol, "Sector": sector,
                    "SectorIndexSymbol": index_symbol,
                })
                print(f"[SECTOR] Candidate classification {symbol}: {sector} via official NSE sector='{nse_sector}'")
            else:
                sector, index_symbol = "", ""
                status = "WAIT_FOR_DATA"
                labels = [
                    label for label in (
                        f"NSE sector='{nse_sector}'" if nse_sector else "",
                        f"NSE industry='{nse_industry}'" if nse_industry else "",
                        f"NSE basicIndustry='{basic_industry}'" if basic_industry else "",
                        f"Nifty 500 Industry='{industry}'" if industry else "",
                    ) if label
                ]
                if labels:
                    reason = (
                        "Official classification found but no exact tracked benchmark mapping: "
                        + "; ".join(labels)
                        + "; no sector guessed"
                    )
                else:
                    reason = (
                        "Not found in refreshed tracked-sector constituent feeds, official NSE "
                        "quote classification, or official Nifty 500 classification; no sector guessed"
                    )
                print(f"[SECTOR] Candidate classification {symbol}: WAIT_FOR_DATA ({reason})")

        # Preserve the official NSE labels in the audit even when Nifty 500
        # Industry was the source that supplied the benchmark mapping.
        audit_rows.append({
            "Date": asof.strftime("%Y-%m-%d"),
            "TckrSymb": symbol,
            "MappingStatus": status,
            "NSEMacro": macro,
            "NSESector": nse_sector,
            "NSEIndustry": nse_industry or industry,
            "NSEBasicIndustry": basic_industry,
            "MappedSector": sector,
            "SectorIndexSymbol": index_symbol,
            "Reason": reason,
        })

    report_dir = Path("data") / "reports"
    report_dir.mkdir(parents=True, exist_ok=True)
    audit_path = report_dir / f"sector_candidate_mapping_{asof.strftime('%Y%m%d')}.csv"
    pd.DataFrame(audit_rows, columns=[
        "Date", "TckrSymb", "MappingStatus", "NSEMacro", "NSESector",
        "NSEIndustry", "NSEBasicIndustry", "MappedSector", "SectorIndexSymbol", "Reason",
    ]).to_csv(audit_path, index=False)
    print(f"[SECTOR] Candidate mapping audit: {audit_path} ({len(audit_rows)} symbols)")
    print(
        "[SECTOR] Candidate sector mapping statuses: "
        f"{pd.Series([r['MappingStatus'] for r in audit_rows]).value_counts().to_dict() if audit_rows else {}}"
    )
    return mapping_rows



def _remove_stale_unverified_candidate_mappings(
    old_map: pd.DataFrame,
    audit_path: Path,
    fresh_symbols: set[str] | None = None,
) -> pd.DataFrame:
    """Drop cached mappings for shortlisted symbols whose current audit is unresolved.

    Cached sector rows remain useful for non-candidate symbols. But when a current
    shortlist audit explicitly says WAIT_FOR_DATA or says an ETF benchmark is
    unsupported/required, an older cached mapping must not silently override it.
    Fresh official constituent/targeted mappings always take precedence.
    """
    if old_map.empty or not audit_path.exists():
        return old_map
    try:
        audit = pd.read_csv(audit_path)
    except Exception as exc:
        print(f"[SECTOR] Could not read candidate mapping audit for cache reconciliation: {exc}")
        return old_map
    required = {"TckrSymb", "MappingStatus"}
    if not required.issubset(audit.columns):
        print("[SECTOR] Candidate mapping audit missing required columns; cached map left unchanged")
        return old_map
    unresolved_statuses = {
        "WAIT_FOR_DATA",
        "ETF_UNDERLYING_INDEX_UNSUPPORTED",
        "ETF_UNDERLYING_INDEX_REQUIRED",
    }
    unresolved = {
        _clean_symbol(row.TckrSymb)
        for row in audit.itertuples(index=False)
        if str(row.MappingStatus).strip().upper() in unresolved_statuses
    } - {""}
    fresh_symbols = {_clean_symbol(symbol) for symbol in (fresh_symbols or set())} - {""}
    stale_to_drop = unresolved - fresh_symbols
    if not stale_to_drop:
        return old_map
    before = len(old_map)
    filtered = old_map[~old_map["TckrSymb"].map(_clean_symbol).isin(stale_to_drop)].copy()
    removed = before - len(filtered)
    if removed:
        print(
            "[SECTOR] Removed stale cached candidate mappings after current audit: "
            f"symbols={sorted(stale_to_drop)}, rows_removed={removed}"
        )
    return filtered


def _scope_mapping_rows_to_candidates(
    rows: list[dict[str, str]] | pd.DataFrame,
    candidate_symbols: list[str],
) -> pd.DataFrame:
    """Return only current candidate mappings for persistent sector_map.csv.

    Full official index constituent lists remain transient reference data used
    to identify shortlisted members; they are not persisted as mapped stocks.
    """
    candidate_set = {_clean_symbol(symbol) for symbol in candidate_symbols} - {""}
    frame = pd.DataFrame(rows, columns=MAP_COLUMNS) if not isinstance(rows, pd.DataFrame) else rows.copy()
    if frame.empty:
        return pd.DataFrame(columns=MAP_COLUMNS)
    return frame[
        frame["TckrSymb"].map(_clean_symbol).isin(candidate_set)
    ][MAP_COLUMNS].drop_duplicates(subset=["TckrSymb"], keep="first").reset_index(drop=True)


def refresh_sector_inputs(asof_date: Any, force: bool = False, candidate_symbols: list[str] | None = None) -> dict[str, Any]:
    """Refresh sector_map.csv and sector_history.csv for a specific EOD date."""
    INPUT_DIR.mkdir(parents=True, exist_ok=True)
    asof = pd.to_datetime(asof_date, errors="coerce")
    if pd.isna(asof):
        raise ValueError(f"Invalid sector EOD date: {asof_date!r}")
    asof = pd.Timestamp(asof).normalize()
    session = requests.Session()
    mappings: list[dict[str, str]] = []
    successful_maps = 0
    seen_symbols: set[str] = set()

    # Warm the official host session before downloading its CSV files.
    try:
        session.get("https://www.niftyindices.com/indices/equity/sectoral-indices/nifty-auto", headers=HEADERS, timeout=12)
    except Exception:
        pass
    for sector, filenames, _index_name, index_symbol in SECTOR_INDICES:
        rows = _download_constituents(session, sector, filenames, index_symbol)
        if rows:
            successful_maps += 1
            for row in rows:
                symbol = row["TckrSymb"]
                # First matching tracked sector wins for symbols in multiple indices.
                if symbol not in seen_symbols:
                    mappings.append(row)
                    seen_symbols.add(symbol)
        time.sleep(0.1)

    # Targeted shortlist mapping: tracked-index membership first, then official
    # NSE quote sector classification, then the exact official Nifty 500 Industry
    # taxonomy fallback. NSE quote data is requested only when the Nifty 500
    # label cannot already map to a tracked benchmark.
    candidate_symbols = candidate_symbols or []
    nifty500_industries = _download_nifty500_industries(session) if candidate_symbols else {}
    etf_symbols = _download_official_etf_symbols(session) if candidate_symbols else set()
    existing_mapping_by_symbol = {
        row["TckrSymb"]: row for row in mappings if row.get("TckrSymb")
    }

    nse_classifications: dict[str, dict[str, str]] = {}
    quote_candidates = []
    for raw_symbol in candidate_symbols:
        symbol = _clean_symbol(raw_symbol)
        if not symbol or symbol in existing_mapping_by_symbol or symbol in etf_symbols:
            continue
        if INDUSTRY_TO_TRACKED_INDEX.get(nifty500_industries.get(symbol, "")):
            continue
        quote_candidates.append(symbol)

    if quote_candidates:
        _warm_nse_session(session)
        for symbol in quote_candidates:
            try:
                info = _nse_quote_industry_classification(session, symbol)
                if any(str(value or "").strip() for value in info.values()):
                    nse_classifications[symbol] = info
                else:
                    print(f"[SECTOR] NSE quote classification empty for {symbol}")
            except Exception as exc:
                # A failed quote must not break the refresh or create a guessed mapping.
                print(f"[SECTOR] NSE quote classification unavailable for {symbol}: {exc}")
            time.sleep(0.25)

    targeted_mappings = _targeted_shortlist_mappings(
        candidate_symbols=candidate_symbols,
        existing_mapping_by_symbol=existing_mapping_by_symbol,
        nifty500_industries=nifty500_industries,
        asof=asof,
        nse_classifications=nse_classifications,
        etf_symbols=etf_symbols,
    )
    for row in targeted_mappings:
        symbol = row["TckrSymb"]
        if symbol not in seen_symbols:
            mappings.append(row)
            seen_symbols.add(symbol)

    # Use all official index constituents in memory to determine whether a
    # shortlisted symbol belongs to a tracked sector index, but persist only
    # mappings for the current shortlisted/analysis-candidate symbols. The
    # benchmark constituent feeds are reference data, not a request to map every
    # constituent as a company candidate.
    candidate_symbol_set = {_clean_symbol(symbol) for symbol in candidate_symbols} - {""}
    new_map = _scope_mapping_rows_to_candidates(mappings, candidate_symbols)
    old_map = pd.DataFrame(columns=MAP_COLUMNS)
    if MAP_PATH.exists():
        try:
            candidate = pd.read_csv(MAP_PATH)
            if set(MAP_COLUMNS).issubset(candidate.columns):
                old_map = candidate[MAP_COLUMNS]
                # Keep the persistent mapping cache scoped to this run's shortlist
                # only. Official sector-index constituents are fetched fresh and
                # held in memory above for membership checks; they are not cached
                # as if every constituent were a shortlisted stock.
                old_map = old_map[
                    old_map["TckrSymb"].map(_clean_symbol).isin(candidate_symbol_set)
                ]
                # A current official ETF-list match overrides stale cached company-sector rows.
                if etf_symbols and not old_map.empty:
                    old_map = old_map[
                        ~old_map["TckrSymb"].map(_clean_symbol).isin(etf_symbols)
                    ]
        except Exception:
            pass
    # Reconcile current candidate audit against the persistent cache. Without this,
    # old sector rows (e.g. a prior SPENCERS/MODINATUR mapping) can survive even
    # when today's official audit explicitly says WAIT_FOR_DATA. Do not remove
    # symbols supported by the current official refresh.
    audit_path = Path("data") / "reports" / f"sector_candidate_mapping_{asof.strftime('%Y%m%d')}.csv"
    old_map = _remove_stale_unverified_candidate_mappings(
        old_map, audit_path, fresh_symbols=set(new_map["TckrSymb"].map(_clean_symbol))
    )

    # Fresh official membership takes precedence; cached rows only fill symbols absent from refresh.
    map_frame = pd.concat([new_map, old_map], ignore_index=True).drop_duplicates(subset=["TckrSymb"], keep="first")
    if not map_frame.empty:
        map_frame = map_frame.sort_values("TckrSymb")
        map_frame.to_csv(MAP_PATH, index=False)
    else:
        print("[SECTOR] No official constituent mappings retrieved; existing map preserved if present")

    new_history_rows, sectors_with_asof_new = _history_from_nse_archive(session, asof)
    archive_exact_count = sectors_with_asof_new
    # Forward-only snapshot fallback: never use the current API to backfill an
    # earlier date or before the official EOD cutoff.
    if sectors_with_asof_new < len(SECTOR_INDICES):
        snapshot_rows, snapshot_exact = _history_from_nse_all_indices_snapshot(session, asof)
        if snapshot_rows:
            merged_snapshot = {(row["Date"], row["Sector"]): row["Close"] for row in new_history_rows}
            for row in snapshot_rows:
                merged_snapshot.setdefault((row["Date"], row["Sector"]), row["Close"])
            new_history_rows = [
                {"Date": date, "Sector": sector, "Close": close}
                for (date, sector), close in merged_snapshot.items()
            ]
            sectors_with_asof_new = len({
                row["Sector"] for row in new_history_rows if row["Date"] == asof.strftime("%Y-%m-%d")
            })
            print(
                f"[SECTOR] NSE current snapshot fallback exact-date sectors="
                f"{sectors_with_asof_new}/{len(SECTOR_INDICES)} (snapshot reported {snapshot_exact})"
            )
    # If official daily archive and current snapshot still lack exact-date closes,
    # retry the official Nifty Indices historical-data service for remaining gaps.
    if sectors_with_asof_new < len(SECTOR_INDICES):
        exact_date_text = asof.strftime("%Y-%m-%d")
        archive_exact_sectors = {row["Sector"] for row in new_history_rows if row.get("Date") == exact_date_text}
        missing_sectors = {item[0] for item in SECTOR_INDICES} - archive_exact_sectors
        print(f"[SECTOR] Index-history fallback limited to missing exact-date sectors: {sorted(missing_sectors)}")
        fallback_rows, fallback_exact = _history_from_niftyindices_api(session, asof, sectors_to_fetch=missing_sectors)
        if fallback_rows:
            merged = {(row["Date"], row["Sector"]): row["Close"] for row in new_history_rows}
            for row in fallback_rows:
                merged[(row["Date"], row["Sector"])] = row["Close"]
            new_history_rows = [
                {"Date": date, "Sector": sector, "Close": close}
                for (date, sector), close in merged.items()
            ]
            sectors_with_asof_new = len({row["Sector"] for row in new_history_rows if row["Date"] == asof.strftime("%Y-%m-%d")})
            print(f"[SECTOR] Official Nifty Indices fallback exact-date sectors={sectors_with_asof_new}/{len(SECTOR_INDICES)} (fallback reported {fallback_exact})")
    new_history = pd.DataFrame(new_history_rows, columns=HISTORY_COLUMNS)
    old_history = pd.DataFrame(columns=HISTORY_COLUMNS)
    if HISTORY_PATH.exists():
        try:
            candidate = pd.read_csv(HISTORY_PATH)
            if set(HISTORY_COLUMNS).issubset(candidate.columns):
                old_history = candidate[HISTORY_COLUMNS]
        except Exception:
            pass
    history_frame = pd.concat([old_history, new_history], ignore_index=True)
    if not history_frame.empty:
        history_frame["Date"] = pd.to_datetime(history_frame["Date"], errors="coerce")
        history_frame["Close"] = pd.to_numeric(history_frame["Close"], errors="coerce")
        history_frame = history_frame.dropna(subset=["Date", "Sector", "Close"])
        history_frame = history_frame.drop_duplicates(subset=["Date", "Sector"], keep="last").sort_values(["Sector", "Date"])
        history_frame["Date"] = history_frame["Date"].dt.strftime("%Y-%m-%d")
        history_frame.to_csv(HISTORY_PATH, index=False)
    else:
        print("[SECTOR] No official sector history retrieved; existing history preserved if present")

    exact_history = history_frame[pd.to_datetime(history_frame["Date"], errors="coerce").dt.normalize().eq(asof)] if not history_frame.empty else pd.DataFrame()
    sectors_with_asof = int(exact_history["Sector"].nunique()) if not exact_history.empty else 0
    history_success = len({r["Sector"] for r in new_history_rows if r["Date"] == asof.strftime("%Y-%m-%d")})
    targeted_count = len(targeted_mappings)
    print(f"[SECTOR] Mapping rows: {len(map_frame)}; constituent feeds: {successful_maps}/{len(SECTOR_INDICES)}; targeted shortlist mappings added: {targeted_count}")
    print(
        f"[SECTOR] History rows: {len(history_frame)}; official exact-date sector closes: "
        f"{sectors_with_asof}; fresh NSE archive sectors: {archive_exact_count}; "
        f"fresh exact-date sectors incl. forward-only snapshot: {history_success}"
    )
    if sectors_with_asof == 0:
        print("[SECTOR] No exact-date sector history available; SectorStrengthStatus remains WAIT_FOR_DATA")
    return {
        "mapping_rows": len(map_frame),
        "history_rows": len(history_frame),
        "sectors_with_asof": sectors_with_asof,
        "fresh_archive_sectors": archive_exact_count,
        "fresh_exact_date_sectors": history_success,
        "constituent_feeds": successful_maps,
        "targeted_shortlist_mappings": len(targeted_mappings),
        "reused": False,
    }


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Refresh V8 sector inputs")
    parser.add_argument("--date", required=True, help="EOD date, YYYY-MM-DD")
    parser.add_argument("--force", action="store_true", help="Force refresh cached inputs")
    args = parser.parse_args()
    print(json.dumps(refresh_sector_inputs(args.date, force=args.force), default=str))
