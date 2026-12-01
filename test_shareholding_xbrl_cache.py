from datetime import datetime, timezone
import hashlib
import json

import pytest

from shareholding_xbrl_cache import record_shareholding_xml, verify_shareholding_cache


URL = "https://nsearchives.nseindia.in/corporate/SHAREHOLDING_ABC.xml"
STAMP = datetime(2026, 12, 1, tzinfo=timezone.utc)


def _make_cache(tmp_path, payload=b"<xbrl>test</xbrl>"):
    root = tmp_path / "shareholding_xbrl"
    xml = root / "xbrl" / (hashlib.sha256(URL.encode()).hexdigest()[:20] + ".xml")
    xml.parent.mkdir(parents=True)
    xml.write_bytes(payload)
    return root, xml


def test_record_and_verify_official_shareholding_xml(tmp_path):
    root, xml = _make_cache(tmp_path)
    item = record_shareholding_xml(root, xml, symbol="ABC", official_filing_url=URL,
                                   period_end="2026-09-30", downloaded_now=True, now=STAMP)
    assert item["fetch_time_known"] is True
    assert verify_shareholding_cache(root)["mapped_xml_files"] == 1


def test_cache_hit_preserves_original_fetch_time(tmp_path):
    root, xml = _make_cache(tmp_path)
    first = record_shareholding_xml(root, xml, symbol="ABC", official_filing_url=URL,
                                    period_end="2026-09-30", downloaded_now=True, now=STAMP)
    later = datetime(2026, 12, 2, tzinfo=timezone.utc)
    second = record_shareholding_xml(root, xml, symbol="ABC", official_filing_url=URL,
                                     period_end="2026-09-30", downloaded_now=False, now=later)
    assert second["fetched_at_utc"] == first["fetched_at_utc"]
    assert second["last_used_at_utc"] != first["last_used_at_utc"]


def test_corrupt_manifest_fails_closed(tmp_path):
    root, xml = _make_cache(tmp_path)
    manifest = root / "xbrl" / "metadata.json"
    manifest.write_text(json.dumps({"schema_version": 99, "files": {}}))
    with pytest.raises(ValueError, match="corrupt or incompatible"):
        record_shareholding_xml(root, xml, symbol="ABC", official_filing_url=URL,
                                period_end="2026-09-30", downloaded_now=False, now=STAMP)


def test_non_official_url_and_wrong_hash_filename_rejected(tmp_path):
    root, xml = _make_cache(tmp_path)
    with pytest.raises(ValueError, match="official NSE"):
        record_shareholding_xml(root, xml, symbol="ABC", official_filing_url="https://example.com/x.xml",
                                period_end="2026-09-30", downloaded_now=True, now=STAMP)
    with pytest.raises(ValueError, match="filename"):
        record_shareholding_xml(root, root / "xbrl" / "wrong.xml", symbol="ABC", official_filing_url=URL,
                                period_end="2026-09-30", downloaded_now=True, now=STAMP)


def test_hash_mismatch_fails_verification(tmp_path):
    root, xml = _make_cache(tmp_path)
    record_shareholding_xml(root, xml, symbol="ABC", official_filing_url=URL,
                            period_end="2026-09-30", downloaded_now=True, now=STAMP)
    xml.write_bytes(b"<xbrl>changed</xbrl>")
    with pytest.raises(ValueError, match="hash/size mismatch"):
        verify_shareholding_cache(root)
