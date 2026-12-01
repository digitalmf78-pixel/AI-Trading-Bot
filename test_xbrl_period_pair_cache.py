import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from xbrl_period_pair_cache import record_cache_file


NOW = datetime(2026, 12, 1, 5, 0, tzinfo=timezone.utc)
URL = "https://nsearchives.nseindia.in/corporate/xbrl/annual-AAA.xml"


def _cache_file(tmp_path, url=URL):
    root = tmp_path / "data/cache/xbrl_period_pairs"
    root.mkdir(parents=True, exist_ok=True)
    target = root / (hashlib.sha256(url.encode()).hexdigest()[:16] + ".xml")
    target.write_bytes(b"<xbrl>official test data</xbrl>")
    return root, target


def test_records_downloaded_file_with_hash_and_provenance(tmp_path):
    root, target = _cache_file(tmp_path)
    record = record_cache_file(
        root, target, symbol="AAA", filing_type="annual",
        official_filing_url=URL, period_end="2026-03-31",
        reporting_basis="STANDALONE", downloaded_now=True, now=NOW,
    )
    manifest = json.loads((root / "metadata.json").read_text())
    assert manifest["schema_version"] == 1
    assert record["fetch_time_known"] is True
    assert record["fetched_at_utc"] == NOW.isoformat()
    assert record["provenance"] == "FETCHED_BY_AUDIT"
    assert record["sha256"] == hashlib.sha256(target.read_bytes()).hexdigest()


def test_preexisting_file_is_not_given_a_fake_fetch_timestamp(tmp_path):
    root, target = _cache_file(tmp_path)
    record = record_cache_file(
        root, target, symbol="AAA", filing_type="nine_month",
        official_filing_url=URL, period_end="2025-12-31",
        reporting_basis="STANDALONE", downloaded_now=False, now=NOW,
    )
    assert record["fetch_time_known"] is False
    assert record["fetched_at_utc"] == ""
    assert record["provenance"] == "FETCH_TIME_UNKNOWN_PRE_EXISTING"


def test_existing_fetch_timestamp_is_preserved_on_cache_hit(tmp_path):
    root, target = _cache_file(tmp_path)
    first = record_cache_file(
        root, target, symbol="AAA", filing_type="annual",
        official_filing_url=URL, period_end="2026-03-31",
        reporting_basis="STANDALONE", downloaded_now=True, now=NOW,
    )
    later = datetime(2026, 12, 2, 5, 0, tzinfo=timezone.utc)
    second = record_cache_file(
        root, target, symbol="AAA", filing_type="annual",
        official_filing_url=URL, period_end="2026-03-31",
        reporting_basis="STANDALONE", downloaded_now=False, now=later,
    )
    assert second["fetched_at_utc"] == first["fetched_at_utc"]
    assert second["last_used_at_utc"] == later.isoformat()


def test_redownload_updates_fetch_timestamp_and_content_hash(tmp_path):
    root, target = _cache_file(tmp_path)
    first = record_cache_file(
        root, target, symbol="AAA", filing_type="annual",
        official_filing_url=URL, period_end="2026-03-31",
        reporting_basis="STANDALONE", downloaded_now=True, now=NOW,
    )
    later = datetime(2026, 12, 3, 5, 0, tzinfo=timezone.utc)
    target.write_bytes(b"<xbrl>redownloaded official data</xbrl>")
    second = record_cache_file(
        root, target, symbol="AAA", filing_type="annual",
        official_filing_url=URL, period_end="2026-03-31",
        reporting_basis="STANDALONE", downloaded_now=True, now=later,
    )
    assert second["fetched_at_utc"] == later.isoformat()
    assert second["fetched_at_utc"] != first["fetched_at_utc"]
    assert second["sha256"] == hashlib.sha256(target.read_bytes()).hexdigest()


def test_corrupt_manifest_fails_closed(tmp_path):
    root, target = _cache_file(tmp_path)
    (root / "metadata.json").write_text("{broken")
    with pytest.raises(RuntimeError, match="corrupt"):
        record_cache_file(
            root, target, symbol="AAA", filing_type="annual",
            official_filing_url=URL, period_end="2026-03-31",
            reporting_basis="STANDALONE", downloaded_now=False, now=NOW,
        )


def test_rejects_url_filename_mismatch_and_path_escape(tmp_path):
    root, target = _cache_file(tmp_path)
    with pytest.raises(ValueError, match="filename"):
        record_cache_file(
            root, target, symbol="AAA", filing_type="annual",
            official_filing_url="https://nsearchives.nseindia.in/other.xml",
            period_end="2026-03-31", reporting_basis="STANDALONE",
            downloaded_now=False, now=NOW,
        )
    outside = tmp_path / "outside.xml"
    outside.write_bytes(b"<xbrl/>")
    with pytest.raises(ValueError, match="inside"):
        record_cache_file(
            root, outside, symbol="AAA", filing_type="annual",
            official_filing_url=URL, period_end="2026-03-31",
            reporting_basis="STANDALONE", downloaded_now=False, now=NOW,
        )
