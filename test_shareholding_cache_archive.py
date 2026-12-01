from pathlib import Path
import json

import pytest

from shareholding_cache_archive import build_archive, restore_archive, verify_archive


def test_archive_round_trip_preserves_all_cache_files(tmp_path: Path):
    source = tmp_path / "source"
    (source / "filing_index").mkdir(parents=True)
    (source / "xbrl").mkdir()
    (source / "filing_index" / "ABC.json").write_text('{"symbol":"ABC"}', encoding="utf-8")
    (source / "xbrl" / "metadata.json").write_text('{"schema_version":1,"files":{}}', encoding="utf-8")
    (source / "xbrl" / "sample.xml").write_text("<xbrl/>", encoding="utf-8")
    archive = tmp_path / "archive"
    manifest = build_archive(source, archive, part_bytes=128)
    assert manifest["file_count"] == 3
    assert verify_archive(archive)["file_count"] == 3
    destination = tmp_path / "restored"
    restore_archive(archive, destination)
    for relative in ("filing_index/ABC.json", "xbrl/metadata.json", "xbrl/sample.xml"):
        assert (destination / relative).read_bytes() == (source / relative).read_bytes()


def test_archive_refuses_empty_cache(tmp_path: Path):
    source = tmp_path / "source"
    source.mkdir()
    with pytest.raises(ValueError, match="empty"):
        build_archive(source, tmp_path / "archive")


def test_corrupt_part_is_rejected(tmp_path: Path):
    source = tmp_path / "source"
    source.mkdir()
    (source / "index.json").write_text('{"ok":true}', encoding="utf-8")
    archive = tmp_path / "archive"
    build_archive(source, archive)
    part = next(archive.glob("*.part"))
    part.write_bytes(b"corrupt")
    with pytest.raises(ValueError, match="integrity mismatch"):
        verify_archive(archive)


def test_manifest_path_traversal_is_rejected(tmp_path: Path):
    source = tmp_path / "source"
    source.mkdir()
    (source / "index.json").write_text("ok", encoding="utf-8")
    archive = tmp_path / "archive"
    build_archive(source, archive)
    manifest_path = archive / "shareholding_cache_archive_manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["files"][0]["path"] = "../escape.txt"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(ValueError, match="Unsafe archive path"):
        verify_archive(archive)


def test_symlink_is_rejected(tmp_path: Path):
    source = tmp_path / "source"
    source.mkdir()
    target = tmp_path / "target.txt"
    target.write_text("x", encoding="utf-8")
    (source / "link.txt").symlink_to(target)
    with pytest.raises(ValueError, match="Symlinks"):
        build_archive(source, tmp_path / "archive")
