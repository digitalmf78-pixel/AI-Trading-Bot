import tempfile
"""Regression tests for the current official Nifty Indices historical-data API."""
import importlib.util
import json
import unittest
from pathlib import Path
from unittest.mock import patch

import pandas as pd

MODULE_PATH = Path(__file__).with_name("sector_data.py")
SPEC = importlib.util.spec_from_file_location("sector_data_official_history_under_test", MODULE_PATH)
sector_data = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(sector_data)


class FakeResponse:
    def __init__(self, status_code=200, payload=None, text="", content_type="application/json; charset=utf-8"):
        self.status_code = status_code
        self._payload = payload
        self.text = text
        self.content = text.encode("utf-8")
        self.headers = {"Content-Type": content_type}
        self.url = "https://www.niftyindices.com/Backpage.aspx/getHistoricaldatatabletoString"

    def json(self):
        if isinstance(self._payload, Exception):
            raise self._payload
        return self._payload


class FakeSession:
    def __init__(self, response):
        self.response = response
        self.calls = []

    def get(self, url, **kwargs):
        self.calls.append(("GET", url, kwargs))
        return FakeResponse(text="<html>official historical data page</html>", content_type="text/html; charset=utf-8")

    def post(self, url, **kwargs):
        self.calls.append(("POST", url, kwargs))
        return self.response


class OfficialIndexHistoryTests(unittest.TestCase):
    def setUp(self):
        self.asof = pd.Timestamp("2026-10-15")

    def test_reads_official_healthcare_closes_and_posts_expected_query(self):
        response = FakeResponse(payload={"d": json.dumps([
            {"HistoricalDate": "15 Oct 2026", "CLOSE": "15721.45"},
            {"HistoricalDate": "14 Oct 2026", "CLOSE": "15663.00"},
        ])})
        session = FakeSession(response)
        with patch.object(sector_data.time, "sleep", return_value=None):
            rows, exact = sector_data._history_from_niftyindices_api(session, self.asof, {"Nifty Healthcare"})
        self.assertEqual(exact, 1)
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["Sector"], "Nifty Healthcare")
        self.assertEqual(rows[0]["Date"], "2026-10-15")
        self.assertAlmostEqual(rows[0]["Close"], 15721.45)
        post_call = next(call for call in session.calls if call[0] == "POST")
        self.assertIn("getHistoricaldatatabletoString", post_call[1])
        self.assertIn("data", post_call[2])
        self.assertNotIn("json", post_call[2])
        body = json.loads(post_call[2]["data"])
        self.assertIn("NIFTY HEALTHCARE", body["cinfo"])

    def test_rejects_invalid_dates_and_closes(self):
        response = FakeResponse(payload={"d": json.dumps([
            {"HistoricalDate": "15 Oct 2026", "CLOSE": "-"},
            {"HistoricalDate": "not-a-date", "CLOSE": "12345.0"},
        ])})
        session = FakeSession(response)
        with patch.object(sector_data.time, "sleep", return_value=None):
            rows, exact = sector_data._history_from_niftyindices_api(session, self.asof, {"Nifty Healthcare"})
        self.assertEqual(rows, [])
        self.assertEqual(exact, 0)

    def test_non_200_stays_missing(self):
        response = FakeResponse(status_code=403, payload={"d": "[]"}, text="blocked", content_type="text/html")
        session = FakeSession(response)
        with patch.object(sector_data.time, "sleep", return_value=None):
            rows, exact = sector_data._history_from_niftyindices_api(session, self.asof, {"Nifty Healthcare"})
        self.assertEqual(rows, [])
        self.assertEqual(exact, 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)


class ArchiveCacheRevalidationTests(unittest.TestCase):
    def _frame(self, count=None):
        names = [item[2] for item in sector_data.SECTOR_INDICES]
        if count is not None:
            names = names[:count]
        return pd.DataFrame({
            "Index Name": names,
            "Index Date": ["19-Oct-2026"] * len(names),
            "Closing Index Value": [100.0] * len(names),
        })

    def _write_cache(self, cache_dir, frame, day):
        cache_dir.mkdir(parents=True, exist_ok=True)
        frame.to_csv(cache_dir / f"ind_close_all_{day.strftime('%d%m%Y')}.csv", index=False)

    def test_complete_cache_is_reused_without_network_request(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache_dir = Path(tmp)
            day = pd.Timestamp("2026-10-19")
            self._write_cache(cache_dir, self._frame(), day)
            session = FakeArchiveSession([])
            with patch.object(sector_data, "CACHE_DIR", cache_dir):
                result = sector_data._download_daily_index_file(session, day)
            self.assertEqual(len(sector_data._archive_sector_coverage(result)), len(sector_data.SECTOR_INDICES))
            self.assertEqual(session.calls, [])

    def test_failed_revalidation_preserves_and_returns_existing_incomplete_cache(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache_dir = Path(tmp)
            day = pd.Timestamp("2026-10-19")
            self._write_cache(cache_dir, self._frame(len(sector_data.SECTOR_INDICES) - 6), day)
            session = FakeArchiveSession([FakeArchiveResponse(403, b"blocked"), FakeArchiveResponse(403, b"blocked")])
            with patch.object(sector_data, "CACHE_DIR", cache_dir):
                result = sector_data._download_daily_index_file(session, day)
            self.assertEqual(len(sector_data._archive_sector_coverage(result)), len(sector_data.SECTOR_INDICES) - 6)
            self.assertEqual(len(session.calls), 2)
            self.assertTrue((cache_dir / "ind_close_all_19102026.csv").exists())

    def test_recent_failed_incomplete_cache_revalidation_uses_cooldown_without_network(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache_dir = Path(tmp)
            day = pd.Timestamp("2026-10-19")
            self._write_cache(cache_dir, self._frame(len(sector_data.SECTOR_INDICES) - 6), day)
            failing = FakeArchiveSession([FakeArchiveResponse(403, b"blocked"), FakeArchiveResponse(403, b"blocked")])
            with patch.object(sector_data, "CACHE_DIR", cache_dir):
                first = sector_data._download_daily_index_file(failing, day)
                second_session = FakeArchiveSession([])
                second = sector_data._download_daily_index_file(second_session, day)
            self.assertEqual(len(sector_data._archive_sector_coverage(first)), len(sector_data.SECTOR_INDICES) - 6)
            self.assertEqual(len(sector_data._archive_sector_coverage(second)), len(sector_data.SECTOR_INDICES) - 6)
            self.assertEqual(len(failing.calls), 2)
            self.assertEqual(second_session.calls, [])
            self.assertTrue((cache_dir / "ind_close_all_19102026.validation.json").exists())

    def test_recent_failed_fetch_without_cache_uses_negative_cache_without_network(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache_dir = Path(tmp)
            day = pd.Timestamp("2026-10-19")
            failing = FakeArchiveSession([
                FakeArchiveResponse(403, b"blocked"),
                FakeArchiveResponse(403, b"blocked"),
            ])
            with patch.object(sector_data, "CACHE_DIR", cache_dir):
                first = sector_data._download_daily_index_file(failing, day)
                second_session = FakeArchiveSession([])
                second = sector_data._download_daily_index_file(second_session, day)
            self.assertTrue(first.empty)
            self.assertTrue(second.empty)
            self.assertEqual(len(failing.calls), 2)
            self.assertEqual(second_session.calls, [])
            self.assertTrue((cache_dir / "ind_close_all_19102026.validation.json").exists())

    def test_incomplete_cache_is_revalidated_and_replaced_by_complete_official_csv(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache_dir = Path(tmp)
            day = pd.Timestamp("2026-10-19")
            self._write_cache(cache_dir, self._frame(len(sector_data.SECTOR_INDICES) - 6), day)
            complete_csv = self._frame().to_csv(index=False).encode("utf-8")
            session = FakeArchiveSession([FakeArchiveResponse(200, complete_csv)])
            with patch.object(sector_data, "CACHE_DIR", cache_dir):
                result = sector_data._download_daily_index_file(session, day)
                cached_after = pd.read_csv(cache_dir / "ind_close_all_19102026.csv")
            self.assertEqual(len(sector_data._archive_sector_coverage(result)), len(sector_data.SECTOR_INDICES))
            self.assertEqual(len(sector_data._archive_sector_coverage(cached_after)), len(sector_data.SECTOR_INDICES))
            self.assertEqual(len(session.calls), 1)


class FakeArchiveResponse:
    def __init__(self, status_code, content):
        self.status_code = status_code
        self.content = content
        self.headers = {"Content-Type": "text/csv" if status_code == 200 else "text/html"}
        self.url = "https://nsearchives.nseindia.com/content/indices/ind_close_all_19102026.csv"
        self.history = []


class FakeArchiveSession:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        if self.responses:
            return self.responses.pop(0)
        return FakeArchiveResponse(403, b"blocked")


if __name__ == "__main__":
    unittest.main(verbosity=2)


class FakeNSEAllIndicesResponse:
    def __init__(self, payload, status_code=200):
        self._payload = payload
        self.status_code = status_code
        self.headers = {"Content-Type": "application/json"}

    def json(self):
        return self._payload


class FakeNSEAllIndicesSession:
    def __init__(self, response):
        self.response = response
        self.calls = []

    def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        return self.response


class NSEAllIndicesSnapshotFallbackTests(unittest.TestCase):
    def setUp(self):
        from datetime import datetime
        from zoneinfo import ZoneInfo
        self.asof = pd.Timestamp("2026-10-19")
        self.after_cutoff = datetime(2026, 10, 19, 16, 0, tzinfo=ZoneInfo("Asia/Kolkata"))
        self.before_cutoff = datetime(2026, 10, 19, 15, 30, tzinfo=ZoneInfo("Asia/Kolkata"))

    def test_accepts_only_exact_tracked_index_names_and_positive_closes(self):
        session = FakeNSEAllIndicesSession(FakeNSEAllIndicesResponse({"data": [
            {"index": "NIFTY AUTO", "last": "25000.50"},
            {"index": "NIFTY OIL & GAS", "last": "12000"},
            {"index": "NIFTY UNKNOWN", "last": "500"},
            {"index": "NIFTY IT", "last": "-"},
        ]}))
        with patch.object(sector_data, "is_trading_session", return_value=True), patch.object(
            sector_data, "_warm_nse_session"
        ):
            rows, exact = sector_data._history_from_nse_all_indices_snapshot(
                session, self.asof, now=self.after_cutoff
            )
        self.assertEqual(exact, 2)
        self.assertEqual({row["Sector"] for row in rows}, {"Nifty Auto", "Nifty Oil and Gas"})
        self.assertTrue(all(row["Date"] == "2026-10-19" for row in rows))
        self.assertEqual(len(session.calls), 1)
        self.assertEqual(session.calls[0][0], "https://www.nseindia.com/api/allIndices")

    def test_before_eod_cutoff_does_not_request_snapshot(self):
        session = FakeNSEAllIndicesSession(FakeNSEAllIndicesResponse({"data": []}))
        rows, exact = sector_data._history_from_nse_all_indices_snapshot(
            session, self.asof, now=self.before_cutoff
        )
        self.assertEqual(rows, [])
        self.assertEqual(exact, 0)
        self.assertEqual(session.calls, [])

    def test_prior_date_is_never_backfilled_from_current_snapshot(self):
        from datetime import timedelta
        session = FakeNSEAllIndicesSession(FakeNSEAllIndicesResponse({"data": [
            {"index": "NIFTY AUTO", "last": "25000.50"},
        ]}))
        with patch.object(sector_data, "is_trading_session", return_value=True):
            rows, exact = sector_data._history_from_nse_all_indices_snapshot(
                session, self.asof - pd.Timedelta(days=1), now=self.after_cutoff
            )
        self.assertEqual(rows, [])
        self.assertEqual(exact, 0)
        self.assertEqual(session.calls, [])

    def test_non_trading_session_does_not_request_snapshot(self):
        session = FakeNSEAllIndicesSession(FakeNSEAllIndicesResponse({"data": [
            {"index": "NIFTY AUTO", "last": "25000.50"},
        ]}))
        with patch.object(sector_data, "is_trading_session", return_value=False):
            rows, exact = sector_data._history_from_nse_all_indices_snapshot(
                session, self.asof, now=self.after_cutoff
            )
        self.assertEqual(rows, [])
        self.assertEqual(exact, 0)
        self.assertEqual(session.calls, [])

    def test_invalid_schema_and_http_error_fail_closed(self):
        for response in (
            FakeNSEAllIndicesResponse({"unexpected": []}),
            FakeNSEAllIndicesResponse({"data": []}, status_code=403),
        ):
            session = FakeNSEAllIndicesSession(response)
            with patch.object(sector_data, "is_trading_session", return_value=True), patch.object(
                sector_data, "_warm_nse_session"
            ):
                rows, exact = sector_data._history_from_nse_all_indices_snapshot(
                    session, self.asof, now=self.after_cutoff
                )
            self.assertEqual(rows, [])
            self.assertEqual(exact, 0)


