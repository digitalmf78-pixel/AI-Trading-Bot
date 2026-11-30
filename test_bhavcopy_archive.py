from datetime import date
import json

import pandas as pd
import pytest

import bhavcopy_archive


def _write(root, day, symbol):
    path = root / f"bhavcopy_{day.strftime('%Y%m%d')}.csv"
    pd.DataFrame({"BizDt": [day.isoformat()], "TckrSymb": [symbol]}).to_csv(path, index=False)
    return path


def test_build_and_verify_manifest_keeps_latest_requested_sessions(tmp_path, monkeypatch):
    monkeypatch.setattr(bhavcopy_archive, "is_trading_session", lambda day: True)
    monkeypatch.setattr(
        bhavcopy_archive,
        "validate_bhavcopy_date",
        lambda frame, expected, source="Bhavcopy": frame
        if set(pd.to_datetime(frame["BizDt"]).dt.date) == {expected}
        else (_ for _ in ()).throw(ValueError("date mismatch")),
    )
    days = [date(2026, 11, 2), date(2026, 11, 3), date(2026, 11, 4)]
    for index, day in enumerate(days):
        _write(tmp_path, day, f"STOCK{index}")

    manifest_path = tmp_path / "bhavcopy_manifest.json"
    manifest = bhavcopy_archive.build_manifest(tmp_path, sessions=2, output=manifest_path)

    assert manifest["session_count"] == 2
    assert manifest["first_session"] == "2026-11-03"
    assert manifest["latest_session"] == "2026-11-04"
    assert [item["rows"] for item in manifest["sessions"]] == [1, 1]
    verified = bhavcopy_archive.verify_manifest(tmp_path, manifest_path)
    assert verified["verified"] is True


def test_verify_rejects_changed_asset_hash(tmp_path, monkeypatch):
    monkeypatch.setattr(bhavcopy_archive, "is_trading_session", lambda day: True)
    monkeypatch.setattr(
        bhavcopy_archive,
        "validate_bhavcopy_date",
        lambda frame, expected, source="Bhavcopy": frame,
    )
    day = date(2026, 11, 4)
    asset = _write(tmp_path, day, "AAA")
    manifest_path = tmp_path / "manifest.json"
    bhavcopy_archive.build_manifest(tmp_path, sessions=1, output=manifest_path)
    asset.write_text("BizDt,TckrSymb\\n2026-11-04,CHANGED\\n", encoding="utf-8")

    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        bhavcopy_archive.verify_manifest(tmp_path, manifest_path)


def test_build_fails_closed_when_required_session_count_is_missing(tmp_path, monkeypatch):
    monkeypatch.setattr(bhavcopy_archive, "is_trading_session", lambda day: True)
    with pytest.raises(ValueError, match="incomplete"):
        bhavcopy_archive.build_manifest(tmp_path, sessions=220)

def test_build_rejects_missing_session_inside_rolling_window(tmp_path, monkeypatch):
    monkeypatch.setattr(bhavcopy_archive, "is_trading_session", lambda day: True)
    monkeypatch.setattr(
        bhavcopy_archive,
        "validate_bhavcopy_date",
        lambda frame, expected, source="Bhavcopy": frame,
    )
    _write(tmp_path, date(2026, 11, 2), "AAA")
    _write(tmp_path, date(2026, 11, 4), "BBB")

    with pytest.raises(ValueError, match="gaps"):
        bhavcopy_archive.build_manifest(tmp_path, sessions=2)
