from __future__ import annotations

import csv
import json
from pathlib import Path

import pytest

from storage_guard import find_oversized_files, split_csv_losslessly


def test_find_oversized_files_reports_individual_file(tmp_path):
    (tmp_path / "small.txt").write_text("ok", encoding="utf-8")
    (tmp_path / "large.bin").write_bytes(b"x" * 2048)
    found = find_oversized_files(tmp_path, 1024)
    assert [(p.name, size) for p, size in found] == [("large.bin", 2048)]


def test_split_csv_preserves_rows_and_header_without_deleting_source(tmp_path):
    source = tmp_path / "events.csv"
    rows = [["Symbol", "Headline"], *[[f"S{i}", "x" * 90] for i in range(30)]]
    with source.open("w", encoding="utf-8", newline="") as handle:
        csv.writer(handle).writerows(rows)

    manifest_path = split_csv_losslessly(source, max_bytes=1024)
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert source.exists()
    assert manifest["verified"] is True
    assert manifest["total_rows"] == 30
    assert manifest["part_count"] > 1

    restored = []
    for part_info in manifest["parts"]:
        part = manifest_path.parent / part_info["path"]
        assert part.stat().st_size <= 1024
        with part.open(encoding="utf-8", newline="") as handle:
            part_rows = list(csv.reader(handle))
        assert part_rows[0] == rows[0]
        restored.extend(part_rows[1:])
    assert restored == rows[1:]


def test_replace_source_only_after_verified_partitions(tmp_path):
    source = tmp_path / "events.csv"
    source.write_text("id,value\n1,alpha\n2,beta\n", encoding="utf-8")
    manifest_path = split_csv_losslessly(source, max_bytes=1024, replace_source=True)
    assert not source.exists()
    assert json.loads(manifest_path.read_text(encoding="utf-8"))["total_rows"] == 2


def test_split_refuses_to_overwrite_existing_parts(tmp_path):
    source = tmp_path / "events.csv"
    source.write_text("id\n1\n", encoding="utf-8")
    output = tmp_path / "events_parts"
    output.mkdir()
    with pytest.raises(FileExistsError):
        split_csv_losslessly(source, output_dir=output, max_bytes=1024)
    assert source.exists()
