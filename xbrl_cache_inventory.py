"""Read-only inventory for diagnostic XBRL and shareholding caches.

This tool never deletes, renames, rewrites, or refreshes cache files. It reports
metadata and SHA-256 hashes so retention decisions can be reviewed safely.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


PERIOD_PAIRS = Path("data/cache/xbrl_period_pairs")
SHAREHOLDING = Path("data/cache/shareholding_xbrl")


def _utc_now(now: datetime | None = None) -> datetime:
    value = now or datetime.now(timezone.utc)
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _age_days(timestamp: datetime | None, now: datetime) -> float | None:
    if timestamp is None:
        return None
    return round((now - timestamp.astimezone(timezone.utc)).total_seconds() / 86400, 3)


def _parse_timestamp(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)
    except (TypeError, ValueError):
        return None


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _files(root: Path) -> list[Path]:
    if not root.exists():
        return []
    if not root.is_dir():
        raise ValueError(f"Cache path exists but is not a directory: {root}")
    return sorted(path for path in root.rglob("*") if path.is_file())


def _file_record(path: Path, base: Path, now: datetime) -> dict[str, Any]:
    stat = path.stat()
    modified = datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc)
    return {
        "path": path.relative_to(base).as_posix(),
        "bytes": stat.st_size,
        "mtime_utc": modified.isoformat(),
        "mtime_age_days": _age_days(modified, now),
        "sha256": _sha256(path),
    }


def inventory_caches(
    repo_root: str | Path = ".",
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Inventory only the two approved cache roots; never mutate them."""
    root = Path(repo_root).resolve()
    current = _utc_now(now)
    period_root = root / PERIOD_PAIRS
    share_root = root / SHAREHOLDING
    period_files = [path for path in _files(period_root) if path.name != "metadata.json"]
    index_root = share_root / "filing_index"
    xml_root = share_root / "xbrl"

    period_metadata_path = period_root / "metadata.json"
    period_metadata_report: dict[str, Any] = {
        "exists": period_metadata_path.is_file(),
        "status": "MISSING",
        "mapped_file_count": 0,
        "hash_or_size_mismatch_count": 0,
        "unmapped_xml_count": 0,
    }
    period_metadata: dict[str, Any] = {}
    if period_metadata_path.is_file():
        try:
            payload = json.loads(period_metadata_path.read_text(encoding="utf-8"))
            if not isinstance(payload, dict) or payload.get("schema_version") != 1 or not isinstance(payload.get("files"), dict):
                raise ValueError("invalid metadata manifest schema")
            period_metadata = payload["files"]
            period_metadata_report.update({
                "status": "VALID",
                "bytes": period_metadata_path.stat().st_size,
                "sha256": _sha256(period_metadata_path),
                "updated_at_utc": str(payload.get("updated_at_utc", "")),
                "manifest_entry_count": len(period_metadata),
                "manifest_entries_without_xml": sum(
                    str(name) not in {path.name for path in period_files}
                    for name in period_metadata
                ),
            })
        except (OSError, UnicodeError, json.JSONDecodeError, ValueError, TypeError):
            period_metadata_report["status"] = "CORRUPT_OR_INVALID"

    period_records = []
    for path in period_files:
        record = _file_record(path, root, current)
        mapped = period_metadata.get(path.name) if period_metadata_report["status"] == "VALID" else None
        if isinstance(mapped, dict):
            url = str(mapped.get("official_filing_url", ""))
            expected_name = hashlib.sha256(url.encode("utf-8")).hexdigest()[:16] + ".xml" if url.startswith("https://nsearchives.nseindia.in/") else ""
            valid_mapping = (
                expected_name == path.name
                and mapped.get("sha256") == record["sha256"]
                and mapped.get("bytes") == record["bytes"]
            )
            if valid_mapping:
                record.update({
                    "url_mapping": "VERIFIED_MANIFEST",
                    "symbol": str(mapped.get("symbol", "")),
                    "filing_type": str(mapped.get("filing_type", "")),
                    "official_filing_url": url,
                    "period_end": str(mapped.get("period_end", "")),
                    "reporting_basis": str(mapped.get("reporting_basis", "")),
                    "first_seen_at_utc": str(mapped.get("first_seen_at_utc", "")),
                    "fetched_at_utc": str(mapped.get("fetched_at_utc", "")),
                    "last_used_at_utc": str(mapped.get("last_used_at_utc", "")),
                    "fetch_time_known": bool(mapped.get("fetch_time_known", False)),
                    "provenance": str(mapped.get("provenance", "")),
                })
                period_metadata_report["mapped_file_count"] += 1
            else:
                record["url_mapping"] = "MANIFEST_HASH_OR_IDENTITY_MISMATCH"
                period_metadata_report["hash_or_size_mismatch_count"] += 1
        else:
            record["url_mapping"] = "NOT_RECORDED"
            period_metadata_report["unmapped_xml_count"] += 1
        record.update({
            "cache_class": "diagnostic_annual_9m_pair",
            "retention_decision": "KEEP_NO_TTL",
            "age_source": "filesystem_mtime_hint_only",
        })
        period_records.append(record)

    index_records = []
    index_by_digest: dict[str, list[dict[str, Any]]] = {}
    for path in _files(index_root):
        record = _file_record(path, root, current)
        record["cache_class"] = "shareholding_filing_index"
        record["retention_decision"] = "KEEP_NO_AUTOMATIC_PRUNE"
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            checked = _parse_timestamp(payload.get("checked_at_utc"))
            latest = payload.get("latest_filing") if isinstance(payload.get("latest_filing"), dict) else {}
            url = str(latest.get("xbrl", "") or "")
            digest = hashlib.sha256(url.encode("utf-8")).hexdigest()[:20] if url else ""
            checked_age = _age_days(checked, current)
            freshness = (
                "MISSING_OR_INVALID_TIMESTAMP" if checked is None
                else "FUTURE_TIMESTAMP" if checked_age is not None and checked_age < 0
                else "STALE_OVER_7_DAYS" if checked_age is not None and checked_age >= 7
                else "FRESH_WITHIN_7_DAYS"
            )
            record.update({
                "metadata_status": "VALID_JSON",
                "symbol": str(payload.get("symbol", path.stem)),
                "status": str(payload.get("status", "")),
                "checked_at_utc": checked.isoformat() if checked else "",
                "checked_age_days": checked_age,
                "metadata_freshness": freshness,
                "refresh_behavior": "REFRESH_ON_NEXT_SYMBOL_LOOKUP" if freshness == "STALE_OVER_7_DAYS" else "NORMAL_LOOKUP_CACHE_POLICY",
                "latest_period_end": str(latest.get("period_end", "")),
                "latest_filing_url_present": bool(url),
                "latest_xml_expected_filename": f"{digest}.xml" if digest else "",
            })
            if digest:
                index_by_digest.setdefault(digest, []).append(record)
            if checked is None:
                record["metadata_status"] = "MISSING_OR_INVALID_CHECKED_AT"
        except (OSError, UnicodeError, json.JSONDecodeError, AttributeError, TypeError):
            record.update({
                "metadata_status": "CORRUPT_OR_UNREADABLE_JSON",
                "retention_decision": "KEEP_AND_REVIEW",
            })
        index_records.append(record)

    xml_records = []
    referenced_digests: set[str] = set()
    for path in _files(xml_root):
        if path.name == "metadata.json":
            continue
        record = _file_record(path, root, current)
        digest = path.stem
        matches = index_by_digest.get(digest, [])
        if matches:
            referenced_digests.add(digest)
        record.update({
            "cache_class": "official_shareholding_xbrl",
            "retention_decision": "KEEP_NO_TTL",
            "matching_index_symbols": sorted({str(item.get("symbol", "")) for item in matches}),
            "referenced_by_current_index": bool(matches),
        })
        if not matches:
            record["review_note"] = "No current filing-index mapping; may be an older filing. Preserve."
        xml_records.append(record)

    orphan_indexes = [
        item for digest, records in index_by_digest.items()
        if digest not in {Path(record["path"]).stem for record in xml_records}
        for item in records
    ]
    groups = {
        "xbrl_period_pairs": period_records,
        "shareholding_filing_index": index_records,
        "shareholding_xbrl": xml_records,
    }
    summaries = {}
    for name, records in groups.items():
        summaries[name] = {
            "file_count": len(records),
            "total_bytes": sum(int(item["bytes"]) for item in records),
            "total_mib": round(sum(int(item["bytes"]) for item in records) / (1024 * 1024), 3),
        }
        if name == "shareholding_filing_index":
            summaries[name]["stale_over_7_days"] = sum(
                item.get("metadata_freshness") == "STALE_OVER_7_DAYS" for item in records
            )
            summaries[name]["invalid_or_future_timestamps"] = sum(
                item.get("metadata_freshness") in {"MISSING_OR_INVALID_TIMESTAMP", "FUTURE_TIMESTAMP"}
                for item in records
            )
    return {
        "schema_version": 1,
        "observed_at_utc": current.isoformat(),
        "mode": "READ_ONLY_DRY_RUN",
        "deletion_performed": False,
        "ttl_enabled": False,
        "repo_root": str(root),
        "summaries": summaries,
        "orphan_shareholding_index_entries_without_xml": len(orphan_indexes),
        "files": groups,
        "xbrl_period_pairs_metadata_manifest": period_metadata_report,
        "safety_notes": [
            "No files were deleted, moved, renamed, or refreshed.",
            "xbrl_period_pairs mtime is an age hint only; it is not proof of safe expiry.",
            "Shareholding XML without a current filing-index mapping may be an older official filing; preserve it.",
            "Malformed or unknown metadata is retained and flagged for manual review.",
            "No automatic 30-day TTL is approved by this inventory.",
        ],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo-root", default=".", help="Repository root (default: current directory)")
    parser.add_argument("--output", default="", help="Optional JSON report path outside the inventoried cache directories")
    args = parser.parse_args(argv)
    report = inventory_caches(args.repo_root)
    rendered = json.dumps(report, indent=2, ensure_ascii=False, sort_keys=True)
    if args.output:
        output = Path(args.output).resolve()
        root = Path(args.repo_root).resolve()
        protected = [(root / PERIOD_PAIRS).resolve(), (root / SHAREHOLDING).resolve()]
        if any(output == path or path in output.parents for path in protected):
            parser.error("--output must be outside the inventoried cache directories")
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(rendered + "\n", encoding="utf-8")
    print(rendered)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
