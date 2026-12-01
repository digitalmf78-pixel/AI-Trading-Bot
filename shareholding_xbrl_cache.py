"""Atomic metadata index for official NSE shareholding XBRL cache files."""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

SCHEMA_VERSION = 1
MANIFEST_NAME = "metadata.json"
ALLOWED_HOSTS = {"nsearchives.nseindia.in", "nsearchives.nseindia.com"}


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _utc_now(value: datetime | None = None) -> str:
    current = value or datetime.now(timezone.utc)
    if current.tzinfo is None:
        raise ValueError("timestamp must be timezone-aware")
    return current.astimezone(timezone.utc).isoformat()


def _load(path: Path) -> dict:
    if not path.exists():
        return {"schema_version": SCHEMA_VERSION, "files": {}}
    payload = json.loads(path.read_text(encoding="utf-8"))
    if (not isinstance(payload, dict) or payload.get("schema_version") != SCHEMA_VERSION
            or not isinstance(payload.get("files"), dict)):
        raise ValueError("Shareholding XBRL metadata is corrupt or incompatible; refusing overwrite")
    return payload


def record_shareholding_xml(
    cache_root: str | Path,
    xml_path: str | Path,
    *,
    symbol: str,
    official_filing_url: str,
    period_end: str,
    downloaded_now: bool,
    now: datetime | None = None,
) -> dict:
    root = Path(cache_root).resolve()
    path = Path(xml_path).resolve()
    try:
        rel = path.relative_to(root)
    except ValueError as exc:
        raise ValueError("XML path escapes shareholding cache root") from exc
    if rel.parent != Path("xbrl") or path.suffix.lower() != ".xml":
        raise ValueError("Shareholding XML must be directly inside the xbrl cache directory")
    parsed = urlparse(official_filing_url)
    if parsed.scheme != "https" or (parsed.hostname or "").lower() not in ALLOWED_HOSTS:
        raise ValueError("Only official NSE XBRL archive URLs are accepted")
    expected = hashlib.sha256(official_filing_url.encode("utf-8")).hexdigest()[:20] + ".xml"
    if path.name != expected:
        raise ValueError("XML filename does not match official filing URL hash")
    if not path.is_file() or path.stat().st_size == 0:
        raise FileNotFoundError("Shareholding XML cache file is missing or empty")

    manifest_path = root / "xbrl" / MANIFEST_NAME
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    payload = _load(manifest_path)
    files = payload["files"]
    previous = files.get(path.name, {})
    timestamp = _utc_now(now)
    item = {
        "official_filing_url": official_filing_url,
        "symbol": str(symbol).strip().upper(),
        "period_end": str(period_end),
        "bytes": path.stat().st_size,
        "sha256": sha256_file(path),
        "first_seen_at_utc": previous.get("first_seen_at_utc", timestamp),
        "fetched_at_utc": timestamp if downloaded_now else previous.get("fetched_at_utc", ""),
        "last_used_at_utc": timestamp,
        "fetch_time_known": bool(downloaded_now or previous.get("fetch_time_known", False)),
        "provenance": "DOWNLOADED_NOW" if downloaded_now else (
            previous.get("provenance", "PRE_EXISTING_WITH_UNKNOWN_FETCH_TIME")
        ),
    }
    files[path.name] = item
    payload["updated_at_utc"] = timestamp
    fd, temp_name = tempfile.mkstemp(prefix="metadata.", suffix=".tmp", dir=manifest_path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(payload, stream, indent=2, sort_keys=True)
            stream.write(chr(10))
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp_name, manifest_path)
    finally:
        if os.path.exists(temp_name):
            os.unlink(temp_name)
    return item


def verify_shareholding_cache(cache_root: str | Path) -> dict:
    root = Path(cache_root).resolve()
    manifest_path = root / "xbrl" / MANIFEST_NAME
    payload = _load(manifest_path)
    xml_dir = root / "xbrl"
    checked = 0
    for name, item in payload["files"].items():
        if Path(name).name != name or not name.endswith(".xml"):
            raise ValueError(f"Unsafe shareholding XML metadata filename: {name!r}")
        url = str(item.get("official_filing_url", ""))
        if (urlparse(url).hostname or "").lower() not in ALLOWED_HOSTS or hashlib.sha256(url.encode()).hexdigest()[:20] + ".xml" != name:
            raise ValueError(f"Shareholding URL identity mismatch: {name}")
        path = xml_dir / name
        if not path.is_file() or path.stat().st_size != item.get("bytes") or sha256_file(path) != item.get("sha256"):
            raise ValueError(f"Shareholding XML hash/size mismatch: {name}")
        checked += 1
    actual_xml = {p.name for p in xml_dir.glob("*.xml") if p.is_file()}
    unmapped = sorted(actual_xml - set(payload["files"]))
    return {
        "status": "VERIFIED",
        "mapped_xml_files": checked,
        "manifest_entries": len(payload["files"]),
        "unmapped_xml_files": len(unmapped),
        "unmapped_filenames": unmapped,
    }
