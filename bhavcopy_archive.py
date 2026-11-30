#!/usr/bin/env python3
"""Build and verify a rolling, checksum-protected NSE Bhavcopy archive manifest."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import tempfile
from datetime import datetime, timedelta

import pandas as pd

from nse_trading_calendar import is_trading_session
from volume_gainer import collect_historical_days, get_latest_eod, validate_bhavcopy_date

MAX_FILE_BYTES = 50 * 1024 * 1024
FORMAT = "nse-bhavcopy-release-archive-v1"


def _date_from_path(path: Path):
    prefix, suffix = "bhavcopy_", ".csv"
    if not path.name.startswith(prefix) or not path.name.endswith(suffix):
        return None
    try:
        return datetime.strptime(path.name[len(prefix):-len(suffix)], "%Y%m%d").date()
    except ValueError:
        return None


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _expected_session_dates(latest, sessions: int) -> list:
    expected = []
    cursor = latest
    for _ in range(370):
        if is_trading_session(cursor):
            expected.append(cursor)
            if len(expected) == sessions:
                return list(reversed(expected))
        cursor -= timedelta(days=1)
    raise ValueError(
        f"Could not identify {sessions} official NSE sessions within 370 calendar days of {latest}"
    )


def build_manifest(root: str | Path, sessions: int = 220, output: str | Path | None = None) -> dict:
    root = Path(root)
    if sessions < 1:
        raise ValueError("sessions must be at least 1")
    candidates = []
    for path in root.glob("bhavcopy_????????.csv"):
        day = _date_from_path(path)
        if day is None:
            continue
        if not is_trading_session(day):
            continue
        size = path.stat().st_size
        if size <= 0 or size >= MAX_FILE_BYTES:
            raise ValueError(f"{path}: file size {size} is empty or reaches the 50 MiB limit")
        frame = pd.read_csv(path)
        validate_bhavcopy_date(frame, day, source=f"Bhavcopy archive build {path}")
        candidates.append((day, path, len(frame), size))

    candidates.sort(key=lambda item: item[0])
    if len(candidates) < sessions:
        raise ValueError(
            f"Bhavcopy archive incomplete: {len(candidates)}/{sessions} valid official sessions"
        )
    selected = candidates[-sessions:]
    expected_dates = _expected_session_dates(selected[-1][0], sessions)
    selected_dates = [item[0] for item in selected]
    if selected_dates != expected_dates:
        missing = sorted(set(expected_dates) - set(selected_dates))
        raise ValueError(
            "Bhavcopy archive has gaps in its latest official-session sequence; "
            f"missing={','.join(day.isoformat() for day in missing[:20])}"
        )
    entries = [
        {
            "date": day.isoformat(),
            "filename": path.name,
            "bytes": size,
            "rows": rows,
            "sha256": _sha256(path),
        }
        for day, path, rows, size in selected
    ]
    manifest = {
        "format": FORMAT,
        "verified": True,
        "session_count": sessions,
        "first_session": entries[0]["date"],
        "latest_session": entries[-1]["date"],
        "sessions": entries,
    }
    if output is not None:
        output = Path(output)
        output.parent.mkdir(parents=True, exist_ok=True)
        fd, temp_name = tempfile.mkstemp(prefix=output.name + ".", suffix=".tmp", dir=str(output.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                json.dump(manifest, stream, indent=2)
                stream.write("\n")
            os.replace(temp_name, output)
        finally:
            if os.path.exists(temp_name):
                os.unlink(temp_name)
    return manifest


def verify_manifest(root: str | Path, manifest_path: str | Path) -> dict:
    root = Path(root)
    manifest = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
    if manifest.get("format") != FORMAT or manifest.get("verified") is not True:
        raise ValueError("Unsupported or unverified Bhavcopy archive manifest")
    entries = manifest.get("sessions")
    expected_count = manifest.get("session_count")
    if not isinstance(entries, list) or len(entries) != expected_count:
        raise ValueError("Manifest session count does not match its session entries")
    dates = []
    for entry in entries:
        path = root / entry["filename"]
        day = datetime.strptime(entry["date"], "%Y-%m-%d").date()
        if _date_from_path(path) != day or not is_trading_session(day):
            raise ValueError(f"Invalid official-session filename/date: {entry['filename']}")
        if not path.is_file():
            raise ValueError(f"Missing Bhavcopy archive asset: {path.name}")
        size = path.stat().st_size
        if size != entry["bytes"] or size <= 0 or size >= MAX_FILE_BYTES:
            raise ValueError(f"Bhavcopy size mismatch or 50 MiB limit exceeded: {path.name}")
        if _sha256(path) != entry["sha256"]:
            raise ValueError(f"Bhavcopy SHA-256 mismatch: {path.name}")
        frame = pd.read_csv(path)
        validate_bhavcopy_date(frame, day, source=f"Bhavcopy archive verify {path}")
        if len(frame) != entry["rows"]:
            raise ValueError(f"Bhavcopy row-count mismatch: {path.name}")
        dates.append(day)
    if dates != sorted(set(dates)):
        raise ValueError("Manifest dates are duplicated or not strictly ascending")
    if dates != _expected_session_dates(dates[-1], expected_count):
        raise ValueError("Manifest does not contain the latest consecutive official NSE sessions")
    if dates[0].isoformat() != manifest.get("first_session"):
        raise ValueError("Manifest first_session mismatch")
    if dates[-1].isoformat() != manifest.get("latest_session"):
        raise ValueError("Manifest latest_session mismatch")
    return manifest


def bootstrap_archive(root: str | Path = "data/bhavcopy", sessions: int = 220) -> dict:
    if sessions < 2:
        raise ValueError("bootstrap requires at least 2 sessions")
    latest_date, latest_raw = get_latest_eod()
    if latest_raw is None or latest_raw.empty:
        raise RuntimeError("Latest official NSE EOD Bhavcopy is unavailable")
    prior_history = collect_historical_days(latest_date, days=sessions - 1)
    if len(prior_history) != sessions - 1:
        raise RuntimeError(
            f"Historical backfill incomplete: {len(prior_history)}/{sessions - 1} prior sessions"
        )
    latest_path = Path(root) / f"bhavcopy_{latest_date.strftime('%Y%m%d')}.csv"
    if not latest_path.is_file():
        raise RuntimeError(f"Latest validated Bhavcopy file was not persisted: {latest_path}")
    validate_bhavcopy_date(
        pd.read_csv(latest_path), latest_date, source=f"Bhavcopy bootstrap {latest_path}"
    )
    manifest_path = Path(root) / "bhavcopy_manifest.json"
    return build_manifest(root, sessions=sessions, output=manifest_path)


def main() -> int:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    bootstrap = sub.add_parser("bootstrap")
    bootstrap.add_argument("--root", default="data/bhavcopy")
    bootstrap.add_argument("--sessions", type=int, default=220)
    build = sub.add_parser("build")
    build.add_argument("--root", default="data/bhavcopy")
    build.add_argument("--sessions", type=int, default=220)
    build.add_argument("--output", default="data/bhavcopy/bhavcopy_manifest.json")
    verify = sub.add_parser("verify")
    verify.add_argument("--root", default="data/bhavcopy")
    verify.add_argument("--manifest", default="data/bhavcopy/bhavcopy_manifest.json")
    args = parser.parse_args()
    if args.command == "bootstrap":
        manifest = bootstrap_archive(args.root, args.sessions)
        print(
            f"BHAVCOPY_ARCHIVE_BOOTSTRAP=VERIFIED sessions={manifest['session_count']} "
            f"range={manifest['first_session']}..{manifest['latest_session']}"
        )
    elif args.command == "build":
        manifest = build_manifest(args.root, args.sessions, args.output)
        print(
            f"BHAVCOPY_ARCHIVE_BUILD=VERIFIED sessions={manifest['session_count']} "
            f"range={manifest['first_session']}..{manifest['latest_session']}"
        )
    else:
        manifest = verify_manifest(args.root, args.manifest)
        print(
            f"BHAVCOPY_ARCHIVE_VERIFY=PASSED sessions={manifest['session_count']} "
            f"range={manifest['first_session']}..{manifest['latest_session']}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
