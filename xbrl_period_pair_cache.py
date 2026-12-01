"""Durable metadata sidecar for diagnostic annual/9M XBRL XML cache files.

The sidecar records URL identity, symbol, filing period, hashes and observation
timestamps. It does not impose a TTL and never deletes XML cache files.
"""
from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


MANIFEST_NAME = "metadata.json"
SCHEMA_VERSION = 1


def _utc_now(now: datetime | None = None) -> datetime:
    value = now or datetime.now(timezone.utc)
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def record_cache_file(
    cache_dir: str | Path,
    file_path: str | Path,
    *,
    symbol: str,
    filing_type: str,
    official_filing_url: str,
    period_end: str,
    reporting_basis: str,
    downloaded_now: bool,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Record a verified cache-file mapping; fail closed on corrupt metadata."""
    root = Path(cache_dir).resolve()
    target = Path(file_path).resolve()
    if root not in target.parents:
        raise ValueError("Cache XML path must be inside the configured cache directory")
    if not target.is_file():
        raise FileNotFoundError(target)
    if not official_filing_url.startswith("https://nsearchives.nseindia.in/"):
        raise ValueError("Only official NSE archive URLs may be recorded")
    expected_name = hashlib.sha256(official_filing_url.encode("utf-8")).hexdigest()[:16] + ".xml"
    if target.name != expected_name:
        raise ValueError("Cache filename does not match the official filing URL hash")

    manifest_path = root / MANIFEST_NAME
    if manifest_path.exists():
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            raise RuntimeError("XBRL period-pair cache metadata is corrupt; refusing to overwrite") from exc
        if not isinstance(manifest, dict) or manifest.get("schema_version") != SCHEMA_VERSION or not isinstance(manifest.get("files"), dict):
            raise RuntimeError("XBRL period-pair cache metadata schema is invalid; refusing to overwrite")
    else:
        manifest = {"schema_version": SCHEMA_VERSION, "files": {}}

    now_text = _utc_now(now).isoformat()
    digest = _sha256(target)
    existing = manifest["files"].get(target.name, {})
    if existing and existing.get("official_filing_url") != official_filing_url:
        raise RuntimeError("Cache filename is already mapped to a different official filing URL")
    first_seen = existing.get("first_seen_at_utc") or now_text
    fetched_at = now_text if downloaded_now else (existing.get("fetched_at_utc") or "")
    record = {
        "filename": target.name,
        "symbol": str(symbol),
        "filing_type": str(filing_type),
        "official_filing_url": official_filing_url,
        "period_end": str(period_end),
        "reporting_basis": str(reporting_basis),
        "first_seen_at_utc": first_seen,
        "fetched_at_utc": fetched_at,
        "last_used_at_utc": now_text,
        "fetch_time_known": bool(fetched_at),
        "provenance": "FETCHED_BY_AUDIT" if downloaded_now else (
            "FETCH_TIME_UNKNOWN_PRE_EXISTING" if not fetched_at else "PREVIOUSLY_FETCHED"
        ),
        "bytes": target.stat().st_size,
        "sha256": digest,
    }
    manifest["files"][target.name] = record
    manifest["updated_at_utc"] = now_text
    temporary = manifest_path.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(temporary, manifest_path)
    return record
