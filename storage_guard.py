"""Repository storage safety checks and lossless CSV partitioning.

The 50 MiB limit is an internal hard guard, intentionally stricter than
GitHub's 100 MB individual-file limit. CSV splitting is opt-in and never
deletes the source unless --replace-source is explicitly supplied.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

DEFAULT_MAX_BYTES = 50 * 1024 * 1024
SKIP_DIRS = {".git", ".venv", "venv", "__pycache__", ".pytest_cache", "node_modules"}


def iter_files(root: Path):
    for current, dirs, files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
        base = Path(current)
        for name in sorted(files):
            path = base / name
            if path.is_symlink():
                continue
            yield path


def find_oversized_files(root: Path, max_bytes: int = DEFAULT_MAX_BYTES):
    root = Path(root)
    return [
        (path, path.stat().st_size)
        for path in iter_files(root)
        if path.stat().st_size > max_bytes
    ]


def _encode_csv_row(row) -> bytes:
    stream = io.StringIO(newline="")
    csv.writer(stream, lineterminator="\n").writerow(row)
    return stream.getvalue().encode("utf-8")


def split_csv_losslessly(
    source: Path,
    output_dir: Path | None = None,
    max_bytes: int = 25 * 1024 * 1024,
    replace_source: bool = False,
) -> Path:
    """Partition a CSV into bounded files and write a verifiable JSON manifest.

    The source is kept by default. If replace_source=True, it is removed only
    after every part has been reopened and its row/column counts verified.
    """
    source = Path(source)
    if not source.is_file() or source.suffix.lower() != ".csv":
        raise ValueError(f"Source must be an existing CSV file: {source}")
    if max_bytes < 1024:
        raise ValueError("max_bytes must be at least 1024 bytes")
    output_dir = Path(output_dir) if output_dir else source.with_name(source.stem + "_parts")
    if output_dir.exists():
        raise FileExistsError(f"Output directory already exists: {output_dir}")
    output_dir.parent.mkdir(parents=True, exist_ok=True)

    temp_dir = Path(tempfile.mkdtemp(prefix=output_dir.name + ".tmp-", dir=output_dir.parent))
    parts = []
    total_rows = 0
    try:
        with source.open("r", encoding="utf-8-sig", newline="") as handle:
            reader = csv.reader(handle)
            try:
                header = next(reader)
            except StopIteration:
                raise ValueError("CSV source is empty; refusing to create empty partitions")
            header_bytes = _encode_csv_row(header)
            if len(header_bytes) > max_bytes:
                raise ValueError("CSV header alone exceeds the configured part size")

            part_index = 0
            part_handle = None
            part_path = None
            part_bytes = 0
            part_rows = 0

            def open_part():
                nonlocal part_index, part_handle, part_path, part_bytes, part_rows
                part_index += 1
                part_path = temp_dir / f"part-{part_index:05d}.csv"
                part_handle = part_path.open("wb")
                part_handle.write(header_bytes)
                part_bytes = len(header_bytes)
                part_rows = 0

            def close_part():
                nonlocal part_handle, part_path, part_bytes, part_rows
                if part_handle is None:
                    return
                part_handle.close()
                digest = hashlib.sha256(part_path.read_bytes()).hexdigest()
                parts.append({
                    "path": part_path.name,
                    "bytes": part_bytes,
                    "rows": part_rows,
                    "sha256": digest,
                })
                part_handle = None

            for row in reader:
                encoded = _encode_csv_row(row)
                if len(encoded) + len(header_bytes) > max_bytes:
                    raise ValueError(f"One CSV row exceeds max part size at source row {total_rows + 2}")
                if part_handle is None:
                    open_part()
                elif part_bytes + len(encoded) > max_bytes:
                    close_part()
                    open_part()
                part_handle.write(encoded)
                part_bytes += len(encoded)
                part_rows += 1
                total_rows += 1
            close_part()

        # Verify every generated part before publishing the directory.
        verified_rows = 0
        for item in parts:
            part = temp_dir / item["path"]
            if part.stat().st_size > max_bytes:
                raise RuntimeError(f"Generated partition exceeds max size: {part.name}")
            with part.open("r", encoding="utf-8", newline="") as handle:
                rows = list(csv.reader(handle))
            if not rows or rows[0] != header or len(rows) - 1 != item["rows"]:
                raise RuntimeError(f"Partition validation failed: {part.name}")
            if hashlib.sha256(part.read_bytes()).hexdigest() != item["sha256"]:
                raise RuntimeError(f"Partition hash validation failed: {part.name}")
            verified_rows += len(rows) - 1
        if verified_rows != total_rows:
            raise RuntimeError("Total partition row count does not match source row count")

        manifest = {
            "format": "csv-partition-manifest-v1",
            "source_file": source.name,
            "encoding": "utf-8",
            "columns": header,
            "total_rows": total_rows,
            "max_part_bytes": max_bytes,
            "part_count": len(parts),
            "parts": parts,
            "verified": True,
        }
        (temp_dir / "manifest.json").write_text(
            json.dumps(manifest, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        temp_dir.rename(output_dir)
        if replace_source:
            # Recheck published manifest and all part hashes before source removal.
            published = json.loads((output_dir / "manifest.json").read_text(encoding="utf-8"))
            if not published.get("verified") or published.get("total_rows") != total_rows:
                raise RuntimeError("Published manifest verification failed; source retained")
            for item in published["parts"]:
                part = output_dir / item["path"]
                if hashlib.sha256(part.read_bytes()).hexdigest() != item["sha256"]:
                    raise RuntimeError("Published partition hash mismatch; source retained")
            source.unlink()
        return output_dir / "manifest.json"
    except Exception:
        shutil.rmtree(temp_dir, ignore_errors=True)
        raise


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Enforce the repository's 50 MiB per-file limit.")
    parser.add_argument("--root", default=".", help="Repository/workspace root to scan")
    parser.add_argument("--max-mb", type=float, default=50.0, help="Maximum individual file size in MiB")
    parser.add_argument("--split-csv", help="Optional CSV path to partition into bounded parts")
    parser.add_argument("--output-dir", help="Optional partition directory")
    parser.add_argument("--part-max-mb", type=float, default=25.0, help="Maximum size of each CSV part in MiB")
    parser.add_argument("--replace-source", action="store_true", help="Remove source CSV only after partition verification")
    args = parser.parse_args(argv)

    if args.split_csv:
        manifest = split_csv_losslessly(
            Path(args.split_csv),
            Path(args.output_dir) if args.output_dir else None,
            int(args.part_max_mb * 1024 * 1024),
            args.replace_source,
        )
        print(f"CSV_PARTITION_MANIFEST={manifest}")
    oversized = find_oversized_files(Path(args.root), int(args.max_mb * 1024 * 1024))
    if oversized:
        for path, size in oversized:
            print(f"FILE_SIZE_LIMIT_EXCEEDED path={path} size_mb={size / 1048576:.2f} limit_mb={args.max_mb:.2f}")
        print("STORAGE_GUARD=FAIL; partition oversized CSV files and update their readers before retrying.")
        return 1
    print(f"STORAGE_GUARD=PASS; no file exceeds {args.max_mb:.2f} MiB.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
