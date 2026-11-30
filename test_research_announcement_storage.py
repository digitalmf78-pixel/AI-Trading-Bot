from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
import pytest

from research_announcement_storage import load_ledger, oversized_files, persist_ledger

COLUMNS = ["Symbol", "EventID", "Headline"]


def test_partition_round_trip_and_remove_legacy_only_after_validation(tmp_path):
    root = tmp_path / "data" / "research"
    root.mkdir(parents=True)
    legacy = root / "historical_nse_announcements.csv"
    parts = root / "historical_nse_announcement_parts"
    frame = pd.DataFrame(
        [{"Symbol": f"S{i}", "EventID": str(i), "Headline": "x" * 120} for i in range(40)],
        columns=COLUMNS,
    )
    frame.to_csv(legacy, index=False)
    manifest_path = persist_ledger(frame, legacy, parts, COLUMNS, part_max_bytes=1024)
    assert not legacy.exists()
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["verified"] is True
    assert manifest["total_rows"] == 40
    assert manifest["part_count"] > 1
    assert all((parts / item["path"]).stat().st_size <= 1024 for item in manifest["parts"])
    restored = load_ledger(legacy, parts, COLUMNS)
    assert restored.to_dict("records") == frame.to_dict("records")


def test_legacy_file_is_read_before_migration(tmp_path):
    legacy = tmp_path / "legacy.csv"
    legacy.write_text("Symbol,EventID,Headline\nABC,1,Hello\n", encoding="utf-8")
    loaded = load_ledger(legacy, tmp_path / "parts", COLUMNS)
    assert loaded.iloc[0].to_dict() == {"Symbol": "ABC", "EventID": "1", "Headline": "Hello"}


def test_partition_hash_mismatch_fails_closed(tmp_path):
    legacy = tmp_path / "legacy.csv"
    parts = tmp_path / "parts"
    frame = pd.DataFrame([{"Symbol": "ABC", "EventID": "1", "Headline": "hello"}], columns=COLUMNS)
    persist_ledger(frame, legacy, parts, COLUMNS, part_max_bytes=1024)
    (parts / "part-00001.csv").write_text("Symbol,EventID,Headline\nBAD,1,changed\n", encoding="utf-8")
    with pytest.raises(RuntimeError, match="hash mismatch"):
        load_ledger(legacy, parts, COLUMNS)


def test_oversized_file_audit(tmp_path):
    root = tmp_path / "research"
    root.mkdir()
    (root / "big.csv").write_bytes(b"x" * 2048)
    assert len(oversized_files(root, max_bytes=1024)) == 1
