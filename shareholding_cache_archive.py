"""Durable, hash-verified archive for the complete NSE shareholding XBRL cache."""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import tarfile
import tempfile
from pathlib import Path, PurePosixPath

FORMAT_VERSION = 1
DEFAULT_PART_BYTES = 40 * 1024 * 1024
HARD_FILE_BYTES = 50 * 1024 * 1024
MANIFEST_NAME = "shareholding_cache_archive_manifest.json"


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _safe_relative(raw: str) -> PurePosixPath:
    rel = PurePosixPath(raw)
    if rel.is_absolute() or not rel.parts or any(p in {"", ".", ".."} for p in rel.parts):
        raise ValueError(f"Unsafe archive path: {raw!r}")
    return rel


def _inventory(root: Path) -> list[dict]:
    rows = []
    for path in sorted(root.rglob("*")):
        if path.is_symlink():
            raise ValueError(f"Symlinks are not allowed in shareholding cache archive: {path}")
        if not path.is_file():
            continue
        rel = path.relative_to(root).as_posix()
        size = path.stat().st_size
        if size >= HARD_FILE_BYTES:
            raise ValueError(f"Cache file exceeds 50 MiB: {rel} ({size} bytes)")
        rows.append({"path": rel, "bytes": size, "sha256": sha256_file(path)})
    return rows


def build_archive(root: Path, output: Path, part_bytes: int = DEFAULT_PART_BYTES) -> dict:
    root, output = root.resolve(), output.resolve()
    if not root.is_dir():
        raise FileNotFoundError(f"Shareholding cache directory missing: {root}")
    if not 1 <= part_bytes < HARD_FILE_BYTES:
        raise ValueError("part_bytes must be positive and below 50 MiB")
    files = _inventory(root)
    if not files:
        raise ValueError("Shareholding cache is empty; refusing to publish an empty archive")
    output.mkdir(parents=True, exist_ok=True)
    for old in output.glob("shareholding-cache-*.part"):
        old.unlink()
    archive = output / "shareholding-cache.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        for item in files:
            tar.add(root / item["path"], arcname=item["path"], recursive=False)
    archive_size, archive_hash = archive.stat().st_size, sha256_file(archive)
    parts = []
    with archive.open("rb") as source:
        index = 0
        while True:
            data = source.read(part_bytes)
            if not data:
                break
            name = f"shareholding-cache-{index:03d}.part"
            target = output / name
            target.write_bytes(data)
            if target.stat().st_size >= HARD_FILE_BYTES:
                raise ValueError(f"Archive part exceeds 50 MiB: {name}")
            parts.append({"name": name, "bytes": target.stat().st_size, "sha256": sha256_file(target)})
            index += 1
    archive.unlink()
    manifest = {
        "format_version": FORMAT_VERSION,
        "source_directory": "data/cache/shareholding_xbrl",
        "file_count": len(files),
        "total_bytes": sum(x["bytes"] for x in files),
        "archive_bytes": archive_size,
        "archive_sha256": archive_hash,
        "parts": parts,
        "files": files,
        "verified": True,
    }
    (output / MANIFEST_NAME).write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    verify_archive(output)
    return manifest


def _load_manifest(archive_dir: Path) -> dict:
    manifest = json.loads((archive_dir / MANIFEST_NAME).read_text(encoding="utf-8"))
    if manifest.get("format_version") != FORMAT_VERSION or manifest.get("verified") is not True:
        raise ValueError("Unsupported or unverified shareholding cache manifest")
    if not manifest.get("parts") or not manifest.get("files"):
        raise ValueError("Shareholding cache archive has no parts or files")
    for part in manifest["parts"]:
        name = part.get("name", "")
        if Path(name).name != name or not name.startswith("shareholding-cache-") or not name.endswith(".part"):
            raise ValueError(f"Unsafe archive part name: {name!r}")
    for item in manifest["files"]:
        _safe_relative(item["path"])
    return manifest


def _join_parts(archive_dir: Path, manifest: dict, target: Path) -> None:
    digest, total = hashlib.sha256(), 0
    with target.open("wb") as output:
        for part in manifest["parts"]:
            path = archive_dir / part["name"]
            if not path.is_file() or path.stat().st_size != part["bytes"] or sha256_file(path) != part["sha256"]:
                raise ValueError(f"Archive part integrity mismatch: {part['name']}")
            with path.open("rb") as source:
                for block in iter(lambda: source.read(1024 * 1024), b""):
                    output.write(block)
                    digest.update(block)
                    total += len(block)
    if total != manifest["archive_bytes"] or digest.hexdigest() != manifest["archive_sha256"]:
        raise ValueError("Reassembled shareholding archive hash/size mismatch")


def verify_archive(archive_dir: Path) -> dict:
    archive_dir = archive_dir.resolve()
    manifest = _load_manifest(archive_dir)
    with tempfile.TemporaryDirectory() as tmp:
        tar_path = Path(tmp) / "archive.tar.gz"
        _join_parts(archive_dir, manifest, tar_path)
        with tarfile.open(tar_path, "r:gz") as tar:
            members = tar.getmembers()
            if any(not m.isfile() for m in members):
                raise ValueError("Archive contains non-file entries")
            if {m.name for m in members} != {x["path"] for x in manifest["files"]}:
                raise ValueError("Archive contents do not match manifest paths")
            for item in manifest["files"]:
                stream = tar.extractfile(item["path"])
                data = stream.read() if stream else None
                if data is None or len(data) != item["bytes"] or hashlib.sha256(data).hexdigest() != item["sha256"]:
                    raise ValueError(f"Cache file integrity mismatch: {item['path']}")
    return manifest


def restore_archive(archive_dir: Path, destination: Path) -> dict:
    archive_dir, destination = archive_dir.resolve(), destination.resolve()
    manifest = verify_archive(archive_dir)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination.parent) as tmp:
        temp_root = Path(tmp)
        tar_path = temp_root / "archive.tar.gz"
        _join_parts(archive_dir, manifest, tar_path)
        extracted = temp_root / "extracted"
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
                raise ValueError(f"Restored cache file failed verification: {item['path']}")
        destination.mkdir(parents=True, exist_ok=True)
        for item in manifest["files"]:
            rel = _safe_relative(item["path"])
            target = destination.joinpath(*rel.parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(extracted.joinpath(*rel.parts), target)
    return manifest


def main() -> int:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    build = sub.add_parser("build")
    build.add_argument("--root", type=Path, default=Path("data/cache/shareholding_xbrl"))
    build.add_argument("--output", type=Path, required=True)
    build.add_argument("--part-mb", type=int, default=40)
    verify = sub.add_parser("verify")
    verify.add_argument("--archive-dir", type=Path, required=True)
    restore = sub.add_parser("restore")
    restore.add_argument("--archive-dir", type=Path, required=True)
    restore.add_argument("--destination", type=Path, default=Path("data/cache/shareholding_xbrl"))
    args = parser.parse_args()
    if args.command == "build":
        result = build_archive(args.root, args.output, args.part_mb * 1024 * 1024)
    elif args.command == "verify":
        result = verify_archive(args.archive_dir)
    else:
        result = restore_archive(args.archive_dir, args.destination)
    print(json.dumps({"status": "VERIFIED", "files": result["file_count"], "parts": len(result["parts"])}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
