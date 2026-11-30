"""Safe partitioned storage for the research-only NSE announcements ledger."""
from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import shutil
import tempfile
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

MAX_FILE_BYTES = 50 * 1024 * 1024
DEFAULT_PART_BYTES = 25 * 1024 * 1024


def _row_bytes(row) -> bytes:
    buffer = io.StringIO(newline="")
    csv.writer(buffer, lineterminator="\n").writerow(row)
    return buffer.getvalue().encode("utf-8")


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def load_ledger(legacy_path: Path, parts_dir: Path, columns: list[str]) -> pd.DataFrame:
    """Load the legacy monolithic CSV or verify and load every partition."""
    if legacy_path.exists():
        return pd.read_csv(legacy_path, dtype=str).fillna("").reindex(columns=columns)
    manifest_path = parts_dir / "manifest.json"
    if not manifest_path.exists():
        backup_dir = parts_dir.with_name(parts_dir.name + ".previous")
        backup_manifest = backup_dir / "manifest.json"
        if backup_manifest.exists():
            parts_dir = backup_dir
            manifest_path = backup_manifest
        else:
            return pd.DataFrame(columns=columns)
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("format") != "nse-announcement-csv-parts-v1" or not manifest.get("verified"):
        raise RuntimeError("Announcement partition manifest is missing or not verified")
    frames = []
    total_rows = 0
    for item in manifest.get("parts", []):
        path = parts_dir / item["path"]
        if not path.is_file() or path.stat().st_size > MAX_FILE_BYTES:
            raise RuntimeError(f"Missing or oversized announcement partition: {path}")
        if _sha256(path) != item.get("sha256"):
            raise RuntimeError(f"Announcement partition hash mismatch: {path}")
        frame = pd.read_csv(path, dtype=str).fillna("")
        if list(frame.columns) != columns or len(frame) != int(item["rows"]):
            raise RuntimeError(f"Announcement partition schema/row count mismatch: {path}")
        total_rows += len(frame)
        frames.append(frame)
    if total_rows != int(manifest.get("total_rows", -1)):
        raise RuntimeError("Announcement partition total row count mismatch")
    return pd.concat(frames, ignore_index=True).reindex(columns=columns) if frames else pd.DataFrame(columns=columns)


def persist_ledger(
    frame: pd.DataFrame,
    legacy_path: Path,
    parts_dir: Path,
    columns: list[str],
    part_max_bytes: int = DEFAULT_PART_BYTES,
) -> Path:
    """Atomically publish verified <=25 MiB CSV parts, then remove legacy CSV."""
    if part_max_bytes <= 0 or part_max_bytes > MAX_FILE_BYTES:
        raise ValueError("part_max_bytes must be between 1 byte and 50 MiB")
    parts_dir.parent.mkdir(parents=True, exist_ok=True)
    backup = parts_dir.with_name(parts_dir.name + ".previous")
    if backup.exists():
        if not parts_dir.exists():
            backup.rename(parts_dir)
        else:
            # A prior run may have stopped after publishing new parts but before
            # removing the old backup. Verify the published set before cleanup.
            load_ledger(Path("__no_legacy_ledger__"), parts_dir, columns)
            shutil.rmtree(backup)
    temp_dir = Path(tempfile.mkdtemp(prefix=parts_dir.name + ".tmp-", dir=parts_dir.parent))
    parts = []
    total_rows = 0
    try:
        header = _row_bytes(columns)
        if len(header) > part_max_bytes:
            raise ValueError("CSV header exceeds configured part size")
        part_index = 0
        handle = None
        part_path = None
        part_bytes = 0
        part_rows = 0

        def open_part():
            nonlocal part_index, handle, part_path, part_bytes, part_rows
            part_index += 1
            part_path = temp_dir / f"part-{part_index:05d}.csv"
            handle = part_path.open("wb")
            handle.write(header)
            part_bytes = len(header)
            part_rows = 0

        def close_part():
            nonlocal handle, part_path, part_bytes, part_rows
            if handle is None:
                return
            handle.close()
            parts.append({
                "path": part_path.name,
                "bytes": part_bytes,
                "rows": part_rows,
                "sha256": _sha256(part_path),
            })
            handle = None

        normalized = frame.reindex(columns=columns).fillna("")
        for row in normalized.itertuples(index=False, name=None):
            values = ["" if pd.isna(value) else str(value) for value in row]
            encoded = _row_bytes(values)
            if len(encoded) + len(header) > part_max_bytes:
                raise ValueError(f"One announcement row exceeds part size at row {total_rows + 1}")
            if handle is None:
                open_part()
            elif part_bytes + len(encoded) > part_max_bytes:
                close_part()
                open_part()
            handle.write(encoded)
            part_bytes += len(encoded)
            part_rows += 1
            total_rows += 1
        close_part()

        verified_rows = 0
        for item in parts:
            path = temp_dir / item["path"]
            if path.stat().st_size > part_max_bytes or _sha256(path) != item["sha256"]:
                raise RuntimeError(f"Generated announcement part failed size/hash validation: {path}")
            with path.open("r", encoding="utf-8", newline="") as source:
                rows = list(csv.reader(source))
            if not rows or rows[0] != columns or len(rows) - 1 != item["rows"]:
                raise RuntimeError(f"Generated announcement part failed schema/row validation: {path}")
            verified_rows += len(rows) - 1
        if verified_rows != total_rows:
            raise RuntimeError("Generated announcement partitions lost or duplicated rows")

        manifest = {
            "format": "nse-announcement-csv-parts-v1",
            "generated_at_utc": datetime.now(timezone.utc).isoformat(),
            "source_legacy_filename": legacy_path.name,
            "columns": columns,
            "total_rows": total_rows,
            "max_part_bytes": part_max_bytes,
            "part_count": len(parts),
            "parts": parts,
            "verified": True,
        }
        (temp_dir / "manifest.json").write_text(
            json.dumps(manifest, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )

        if parts_dir.exists():
            parts_dir.rename(backup)
        try:
            temp_dir.rename(parts_dir)
        except Exception:
            if backup.exists() and not parts_dir.exists():
                backup.rename(parts_dir)
            raise

        published = json.loads((parts_dir / "manifest.json").read_text(encoding="utf-8"))
        if not published.get("verified") or published.get("total_rows") != total_rows:
            raise RuntimeError("Published announcement manifest failed validation")
        for item in published["parts"]:
            path = parts_dir / item["path"]
            if path.stat().st_size > MAX_FILE_BYTES or _sha256(path) != item["sha256"]:
                raise RuntimeError(f"Published announcement part failed validation: {path}")

        if backup.exists():
            shutil.rmtree(backup)
        if legacy_path.exists():
            legacy_path.unlink()
        return parts_dir / "manifest.json"
    except Exception:
        shutil.rmtree(temp_dir, ignore_errors=True)
        raise


def oversized_files(root: Path, max_bytes: int = MAX_FILE_BYTES):
    root = Path(root)
    found = []
    if not root.exists():
        return found
    for current, dirs, files in os.walk(root):
        dirs[:] = [name for name in dirs if ".tmp-" not in name]
        for name in files:
            path = Path(current) / name
            if path.stat().st_size > max_bytes:
                found.append((path, path.stat().st_size))
    return found
