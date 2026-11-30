"""Durable, hash-verified archive for official NSE XBRL XML cache files.

The archive preserves original relative paths. Binary parts are capped below
GitHub's 50 MiB per-file storage rule. Restore verifies every part and every
extracted XML before copying any file into the live cache.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import shutil
import tarfile
import tempfile
from pathlib import Path, PurePosixPath

FORMAT_VERSION = 1
DEFAULT_PART_BYTES = 40 * 1024 * 1024
HARD_FILE_BYTES = 50 * 1024 * 1024
MANIFEST_NAME = "xbrl_evidence_archive_manifest.json"


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _safe_relative(raw: str) -> PurePosixPath:
    path = PurePosixPath(raw)
    if path.is_absolute() or not path.parts or any(p in {"", ".", ".."} for p in path.parts):
        raise ValueError(f"Unsafe archive path: {raw!r}")
    return path


def _inventory(root: Path) -> list[dict]:
    files = sorted(p for p in root.rglob("*.xml") if p.is_file())
    rows = []
    for path in files:
        rel = path.relative_to(root).as_posix()
        size = path.stat().st_size
        if size >= HARD_FILE_BYTES:
            raise ValueError(f"XBRL XML exceeds 50 MiB: {rel} ({size} bytes)")
        rows.append({"path": rel, "bytes": size, "sha256": sha256_file(path)})
    return rows


def build_archive(root: Path, output: Path, part_bytes: int = DEFAULT_PART_BYTES) -> dict:
    root, output = root.resolve(), output.resolve()
    if not root.is_dir():
        raise FileNotFoundError(f"XBRL cache directory missing: {root}")
    if not 1 <= part_bytes < HARD_FILE_BYTES:
        raise ValueError("part_bytes must be positive and below 50 MiB")
    files = _inventory(root)
    if not files:
        raise ValueError("No XML files found; refusing to publish an empty archive")
    output.mkdir(parents=True, exist_ok=True)
    for old in output.glob("xbrl-evidence-*.part"):
        old.unlink()
    for old in output.glob("*.tar.gz"):
        old.unlink()
    archive = output / "xbrl-evidence.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        for item in files:
            tar.add(root / item["path"], arcname=item["path"], recursive=False)
    archive_size = archive.stat().st_size
    archive_hash = sha256_file(archive)
    parts = []
    with archive.open("rb") as source:
        index = 0
        while True:
            data = source.read(part_bytes)
            if not data:
                break
            name = f"xbrl-evidence-{index:03d}.part"
            target = output / name
            target.write_bytes(data)
            if target.stat().st_size >= HARD_FILE_BYTES:
                raise ValueError(f"Archive part exceeds 50 MiB: {name}")
            parts.append({"name": name, "bytes": target.stat().st_size,
                          "sha256": sha256_file(target)})
            index += 1
    archive.unlink()
    manifest = {
        "format_version": FORMAT_VERSION,
        "source_directory": "data/cache/xbrl_samples",
        "xml_file_count": len(files),
        "xml_total_bytes": sum(x["bytes"] for x in files),
        "archive_bytes": archive_size,
        "archive_sha256": archive_hash,
        "parts": parts,
        "files": files,
        "verified": True,
    }
    (output / MANIFEST_NAME).write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    verify_archive(output)
    return manifest


def _load_manifest(archive_dir: Path) -> dict:
    manifest = json.loads((archive_dir / MANIFEST_NAME).read_text(encoding="utf-8"))
    if manifest.get("format_version") != FORMAT_VERSION or manifest.get("verified") is not True:
        raise ValueError("Unsupported or unverified XBRL archive manifest")
    if not manifest.get("parts") or not manifest.get("files"):
        raise ValueError("XBRL archive manifest has no parts or XML entries")
    for part in manifest["parts"]:
        name = part.get("name", "")
        if not name or Path(name).name != name or not name.startswith("xbrl-evidence-") or not name.endswith(".part"):
            raise ValueError(f"Unsafe archive part name: {name!r}")
    for item in manifest["files"]:
        _safe_relative(item["path"])
    return manifest


def _join_parts(archive_dir: Path, manifest: dict, target: Path) -> None:
    digest = hashlib.sha256()
    total = 0
    with target.open("wb") as output:
        for part in manifest["parts"]:
            path = archive_dir / part["name"]
            if path.stat().st_size != part["bytes"] or sha256_file(path) != part["sha256"]:
                raise ValueError(f"Archive part integrity mismatch: {part['name']}")
            with path.open("rb") as source:
                for block in iter(lambda: source.read(1024 * 1024), b""):
                    output.write(block)
                    digest.update(block)
                    total += len(block)
    if total != manifest["archive_bytes"] or digest.hexdigest() != manifest["archive_sha256"]:
        raise ValueError("Reassembled XBRL archive hash/size mismatch")


def verify_archive(archive_dir: Path) -> dict:
    archive_dir = archive_dir.resolve()
    manifest = _load_manifest(archive_dir)
    with tempfile.TemporaryDirectory() as tmp:
        tar_path = Path(tmp) / "archive.tar.gz"
        _join_parts(archive_dir, manifest, tar_path)
        with tarfile.open(tar_path, "r:gz") as tar:
            members = tar.getmembers()
            names = {m.name for m in members if m.isfile()}
            expected = {x["path"] for x in manifest["files"]}
            if names != expected or any(not m.isfile() for m in members):
                raise ValueError("Archive contents do not match manifest paths")
            for item in manifest["files"]:
                member = tar.getmember(item["path"])
                stream = tar.extractfile(member)
                if stream is None:
                    raise ValueError(f"Missing XML content: {item['path']}")
                data = stream.read()
                if len(data) != item["bytes"] or hashlib.sha256(data).hexdigest() != item["sha256"]:
                    raise ValueError(f"XML content integrity mismatch: {item['path']}")
    return manifest


def restore_archive(archive_dir: Path, destination: Path) -> dict:
    archive_dir, destination = archive_dir.resolve(), destination.resolve()
    manifest = verify_archive(archive_dir)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination.parent) as tmp:
        tmp_root = Path(tmp)
        tar_path = tmp_root / "archive.tar.gz"
        _join_parts(archive_dir, manifest, tar_path)
        extracted = tmp_root / "extracted"
        extracted.mkdir()
        with tarfile.open(tar_path, "r:gz") as tar:
            for member in tar.getmembers():
                rel = _safe_relative(member.name)
                target = extracted.joinpath(*rel.parts)
                target.parent.mkdir(parents=True, exist_ok=True)
                source = tar.extractfile(member)
                if source is None:
                    raise ValueError(f"Unable to extract {member.name}")
                with source, target.open("wb") as output:
                    shutil.copyfileobj(source, output)
        for item in manifest["files"]:
            path = extracted.joinpath(*_safe_relative(item["path"]).parts)
            if path.stat().st_size != item["bytes"] or sha256_file(path) != item["sha256"]:
                raise ValueError(f"Restored XML failed verification: {item['path']}")
        destination.mkdir(parents=True, exist_ok=True)
        for item in manifest["files"]:
            rel = _safe_relative(item["path"])
            target = destination.joinpath(*rel.parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(extracted.joinpath(*rel.parts), target)
    return manifest



def audit_evidence_references(repo_root: Path, evidence_csv: Path) -> dict:
    """Fail closed if the durable evidence ledger references missing or changed XML."""
    repo_root = repo_root.resolve()
    evidence_csv = evidence_csv.resolve()
    try:
        evidence_csv.relative_to(repo_root)
    except ValueError as exc:
        raise ValueError("Evidence ledger must be inside repository root") from exc
    if not evidence_csv.is_file():
        raise FileNotFoundError(f"Evidence ledger missing: {evidence_csv}")
    checked = 0
    with evidence_csv.open("r", encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        required = {"EvidenceFilePath", "EvidenceSHA256"}
        if not required.issubset(set(reader.fieldnames or [])):
            raise ValueError("Evidence ledger is missing EvidenceFilePath/EvidenceSHA256 columns")
        for row_number, row in enumerate(reader, start=2):
            raw_path = (row.get("EvidenceFilePath") or "").strip()
            expected_hash = (row.get("EvidenceSHA256") or "").strip().lower()
            if not raw_path or not expected_hash:
                raise ValueError(f"Evidence row {row_number} has an empty XML path or SHA-256")
            rel = _safe_relative(raw_path.replace("\\\\", "/"))
            if rel.parts[:3] != ("data", "cache", "xbrl_samples"):
                raise ValueError(f"Evidence row {row_number} points outside archived XBRL cache: {raw_path}")
            path = (repo_root / Path(*rel.parts)).resolve()
            try:
                path.relative_to(repo_root)
            except ValueError as exc:
                raise ValueError(f"Evidence row {row_number} escapes repository root") from exc
            if not path.is_file():
                raise FileNotFoundError(f"Evidence XML missing for row {row_number}: {raw_path}")
            actual_hash = sha256_file(path)
            if actual_hash != expected_hash:
                raise ValueError(f"Evidence XML SHA-256 mismatch at row {row_number}: {raw_path}")
            checked += 1
    return {"evidence_rows_checked": checked, "status": "VERIFIED"}



def main() -> int:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    build = sub.add_parser("build")
    build.add_argument("--root", type=Path, default=Path("data/cache/xbrl_samples"))
    build.add_argument("--output", type=Path, required=True)
    build.add_argument("--part-mb", type=int, default=40)
    verify = sub.add_parser("verify")
    verify.add_argument("--archive-dir", type=Path, required=True)
    restore = sub.add_parser("restore")
    restore.add_argument("--archive-dir", type=Path, required=True)
    restore.add_argument("--destination", type=Path, default=Path("data/cache/xbrl_samples"))
    audit = sub.add_parser("audit-evidence")
    audit.add_argument("--repo-root", type=Path, default=Path("."))
    audit.add_argument("--evidence", type=Path, default=Path("data/inputs/fundamental_metric_verification_evidence.csv"))
    args = parser.parse_args()
    if args.command == "build":
        result = build_archive(args.root, args.output, args.part_mb * 1024 * 1024)
    elif args.command == "verify":
        result = verify_archive(args.archive_dir)
    elif args.command == "restore":
        result = restore_archive(args.archive_dir, args.destination)
    else:
        result = audit_evidence_references(args.repo_root, args.evidence)
    print(json.dumps(result if args.command == "audit-evidence" else
                     {"status": "VERIFIED", "xml_files": result["xml_file_count"],
                      "parts": len(result["parts"])}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
