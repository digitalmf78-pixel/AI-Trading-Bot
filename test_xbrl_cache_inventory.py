import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from xbrl_cache_inventory import inventory_caches, main
from xbrl_period_pair_cache import record_cache_file


def _write_index(root: Path, symbol: str, url: str, checked_at: str):
    index = root / "data/cache/shareholding_xbrl/filing_index" / f"{symbol}.json"
    index.parent.mkdir(parents=True, exist_ok=True)
    index.write_text(json.dumps({
        "symbol": symbol,
        "checked_at_utc": checked_at,
        "status": "DATA_FOUND",
        "latest_filing": {
            "symbol": symbol,
            "period_end": "2026-09-30",
            "xbrl": url,
        },
    }), encoding="utf-8")
    return index


def test_inventory_is_read_only_and_maps_current_shareholding_xml(tmp_path):
    now = datetime(2026, 11, 30, 12, tzinfo=timezone.utc)
    url = "https://nsearchives.nseindia.com/corporate/xbrl/SHP_AAA.xml"
    _write_index(tmp_path, "AAA", url, "2026-11-29T12:00:00+00:00")
    import hashlib
    digest = hashlib.sha256(url.encode()).hexdigest()[:20]
    xml = tmp_path / "data/cache/shareholding_xbrl/xbrl" / f"{digest}.xml"
    xml.parent.mkdir(parents=True, exist_ok=True)
    xml.write_bytes(b"<xbrl>official filing bytes</xbrl>")
    pair = tmp_path / "data/cache/xbrl_period_pairs" / "pair.xml"
    pair.parent.mkdir(parents=True, exist_ok=True)
    pair.write_bytes(b"<xbrl>diagnostic candidate</xbrl>")

    before = {p: p.read_bytes() for p in (xml, pair, next((tmp_path / "data/cache/shareholding_xbrl/filing_index").glob("*.json")))}
    report = inventory_caches(tmp_path, now=now)

    assert report["mode"] == "READ_ONLY_DRY_RUN"
    assert report["deletion_performed"] is False
    assert report["ttl_enabled"] is False
    assert report["summaries"]["xbrl_period_pairs"]["file_count"] == 1
    assert report["files"]["shareholding_xbrl"][0]["referenced_by_current_index"] is True
    assert report["files"]["shareholding_filing_index"][0]["checked_age_days"] == 1.0
    assert {p: p.read_bytes() for p in before} == before


def test_period_pair_manifest_mapping_is_hash_verified(tmp_path):
    import hashlib

    url = "https://nsearchives.nseindia.in/corporate/xbrl/annual-AAA.xml"
    cache = tmp_path / "data/cache/xbrl_period_pairs"
    cache.mkdir(parents=True, exist_ok=True)
    target = cache / (hashlib.sha256(url.encode()).hexdigest()[:16] + ".xml")
    target.write_bytes(b"<xbrl>period pair data</xbrl>")
    record_cache_file(
        cache, target, symbol="AAA", filing_type="annual",
        official_filing_url=url, period_end="2026-03-31",
        reporting_basis="STANDALONE", downloaded_now=True,
        now=datetime(2026, 11, 30, 12, tzinfo=timezone.utc),
    )

    report = inventory_caches(tmp_path)
    record = report["files"]["xbrl_period_pairs"][0]
    manifest = report["xbrl_period_pairs_metadata_manifest"]
    assert record["url_mapping"] == "VERIFIED_MANIFEST"
    assert record["symbol"] == "AAA"
    assert record["fetch_time_known"] is True
    assert manifest["status"] == "VALID"
    assert manifest["mapped_file_count"] == 1
    assert manifest["hash_or_size_mismatch_count"] == 0


def test_period_pair_manifest_hash_mismatch_is_flagged_and_retained(tmp_path):
    import hashlib

    url = "https://nsearchives.nseindia.in/corporate/xbrl/annual-BBB.xml"
    cache = tmp_path / "data/cache/xbrl_period_pairs"
    cache.mkdir(parents=True, exist_ok=True)
    target = cache / (hashlib.sha256(url.encode()).hexdigest()[:16] + ".xml")
    target.write_bytes(b"<xbrl>original</xbrl>")
    record_cache_file(
        cache, target, symbol="BBB", filing_type="annual",
        official_filing_url=url, period_end="2026-03-31",
        reporting_basis="STANDALONE", downloaded_now=True,
    )
    target.write_bytes(b"<xbrl>tampered</xbrl>")

    report = inventory_caches(tmp_path)
    record = report["files"]["xbrl_period_pairs"][0]
    manifest = report["xbrl_period_pairs_metadata_manifest"]
    assert record["url_mapping"] == "MANIFEST_HASH_OR_IDENTITY_MISMATCH"
    assert record["retention_decision"] == "KEEP_NO_TTL"
    assert manifest["hash_or_size_mismatch_count"] == 1
    assert target.exists()


def test_stale_filing_index_is_flagged_but_not_deleted(tmp_path):
    now = datetime(2026, 11, 30, 12, tzinfo=timezone.utc)
    _write_index(
        tmp_path,
        "STALE",
        "https://nsearchives.nseindia.com/corporate/xbrl/SHP_STALE.xml",
        "2026-11-20T12:00:00+00:00",
    )
    report = inventory_caches(tmp_path, now=now)
    record = report["files"]["shareholding_filing_index"][0]
    summary = report["summaries"]["shareholding_filing_index"]

    assert record["metadata_freshness"] == "STALE_OVER_7_DAYS"
    assert record["refresh_behavior"] == "REFRESH_ON_NEXT_SYMBOL_LOOKUP"
    assert record["retention_decision"] == "KEEP_NO_AUTOMATIC_PRUNE"
    assert summary["stale_over_7_days"] == 1
    assert report["deletion_performed"] is False


def test_unmapped_shareholding_xml_is_preserved_and_flagged(tmp_path):
    xml = tmp_path / "data/cache/shareholding_xbrl/xbrl" / "old-filing.xml"
    xml.parent.mkdir(parents=True, exist_ok=True)
    xml.write_bytes(b"<old/>")
    report = inventory_caches(tmp_path)
    record = report["files"]["shareholding_xbrl"][0]
    assert record["referenced_by_current_index"] is False
    assert record["retention_decision"] == "KEEP_NO_TTL"
    assert "Preserve" in record["review_note"]


def test_corrupt_filing_index_is_flagged_and_never_marked_for_deletion(tmp_path):
    index = tmp_path / "data/cache/shareholding_xbrl/filing_index/BAD.json"
    index.parent.mkdir(parents=True, exist_ok=True)
    index.write_text("{broken", encoding="utf-8")
    report = inventory_caches(tmp_path)
    record = report["files"]["shareholding_filing_index"][0]
    assert record["metadata_status"] == "CORRUPT_OR_UNREADABLE_JSON"
    assert record["retention_decision"] == "KEEP_AND_REVIEW"


def test_inventory_handles_missing_cache_directories(tmp_path):
    report = inventory_caches(tmp_path)
    assert all(value["file_count"] == 0 for value in report["summaries"].values())


def test_report_output_cannot_be_written_inside_protected_cache(tmp_path):
    protected = tmp_path / "data/cache/xbrl_period_pairs/report.json"
    with pytest.raises(SystemExit):
        main(["--repo-root", str(tmp_path), "--output", str(protected)])
    assert not protected.exists()
