from pathlib import Path

import pytest

from xbrl_evidence_archive import (
    MANIFEST_NAME, build_archive, restore_archive, verify_archive,
)


def test_build_verify_and_restore_preserves_paths_and_hashes(tmp_path):
    source = tmp_path / "source"
    (source / "nested").mkdir(parents=True)
    (source / "one.xml").write_bytes(b"<root>one</root>")
    (source / "nested" / "two.xml").write_bytes(b"<root>two</root>")
    archive = tmp_path / "archive"
    manifest = build_archive(source, archive, part_bytes=16)
    assert manifest["xml_file_count"] == 2
    assert (archive / MANIFEST_NAME).is_file()
    assert all(p.stat().st_size < 50 * 1024 * 1024 for p in archive.glob("*.part"))
    assert verify_archive(archive)["xml_file_count"] == 2

    restored = tmp_path / "restored"
    restore_archive(archive, restored)
    assert (restored / "one.xml").read_bytes() == b"<root>one</root>"
    assert (restored / "nested" / "two.xml").read_bytes() == b"<root>two</root>"


def test_corrupt_part_fails_verification(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    (source / "one.xml").write_text("<root/>")
    archive = tmp_path / "archive"
    build_archive(source, archive, part_bytes=32)
    part = next(archive.glob("*.part"))
    part.write_bytes(part.read_bytes() + b"corrupt")
    with pytest.raises(ValueError, match="integrity mismatch"):
        verify_archive(archive)


def test_missing_xml_directory_and_empty_cache_fail_closed(tmp_path):
    with pytest.raises(FileNotFoundError):
        build_archive(tmp_path / "missing", tmp_path / "out")
    empty = tmp_path / "empty"
    empty.mkdir()
    with pytest.raises(ValueError, match="No XML files"):
        build_archive(empty, tmp_path / "out")


def test_manifest_path_traversal_is_rejected(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    (source / "one.xml").write_text("<root/>")
    archive = tmp_path / "archive"
    build_archive(source, archive)
    import json
    path = archive / MANIFEST_NAME
    manifest = json.loads(path.read_text())
    manifest["files"][0]["path"] = "../escape.xml"
    path.write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match="Unsafe archive path"):
        verify_archive(archive)
