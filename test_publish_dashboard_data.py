import csv
import json
import tempfile
import unittest
from pathlib import Path

from scripts.publish_dashboard_data import publish_ecms, publish_nse


def write_csv(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf-8")


class DashboardPublisherTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.artifacts = self.root / "artifacts"
        self.data = self.root / "data"
        self.run = {"id": 123, "run_number": 7, "event": "schedule",
                    "conclusion": "success", "created_at": "2026-12-02T03:50:00Z",
                    "updated_at": "2026-12-02T04:00:00Z", "html_url": "https://example.test/run/123"}

    def tearDown(self):
        self.temp.cleanup()

    def test_nse_success_then_failed_run_retains_last_good_rows(self):
        report = self.artifacts / "nse-v8-reports-123" / "outputs" / "v8_eod_watchlist.csv"
        write_csv(report, [{"TckrSymb": "ABC", "EODWatchlistStatus": "WATCH",
                            "V8Score": "82", "PositionSize": "MUST_NOT_PUBLISH"}])
        publish_nse(self.artifacts, self.data, self.run)
        latest_path = self.data / "nse-v8" / "latest.json"
        first = json.loads(latest_path.read_text(encoding="utf-8"))
        self.assertEqual(first["data_status"]["status"], "AVAILABLE")
        self.assertEqual(first["tables"]["watchlist"][0]["TckrSymb"], "ABC")
        self.assertNotIn("PositionSize", first["tables"]["watchlist"][0])

        failed_artifacts = self.root / "failed-artifacts"
        write_csv(failed_artifacts / "nse-v8-reports-124" / "outputs" / "v8_eod_watchlist.csv",
                  [{"TckrSymb": "BADCO", "EODWatchlistStatus": "WATCH"}])
        failed_run = {**self.run, "id": 124, "conclusion": "failure"}
        publish_nse(failed_artifacts, self.data, failed_run)
        second = json.loads(latest_path.read_text(encoding="utf-8"))
        self.assertEqual(second["data_status"]["status"], "STALE")
        self.assertEqual(second["tables"]["watchlist"][0]["TckrSymb"], "ABC")
        self.assertEqual(second["data_status"]["last_success_at"], self.run["updated_at"])

    def test_ecms_keeps_morning_and_eod_data_in_separate_tables(self):
        report = self.artifacts / "ecms-eod" / "outputs" / "ecms" / "volume_gainers_eod_research.csv"
        page = self.artifacts / "ecms-eod" / "outputs" / "ecms" / "volume_gainers_eod_nse_page.csv"
        summary = self.artifacts / "ecms-eod" / "outputs" / "ecms" / "volume_gainers_eod_summary.json"
        status = self.artifacts / "ecms-eod" / "outputs" / "ecms" / "ecms_execution_status.json"
        write_csv(report, [{"TckrSymb": "EODCO", "EODResearchStatus": "FUNDAMENTAL_PASS"}])
        write_csv(page, [{"TckrSymb": "EODCO", "Volume": "1000"}])
        write_json(summary, {"status": "PASS", "eod_date_ist": "2026-12-02"})
        write_json(status, {"status": "SUCCESS", "mode": "EOD"})
        publish_ecms(self.artifacts, self.data, self.run)

        morning_root = self.root / "morning-artifacts"
        write_csv(morning_root / "ecms-morning" / "outputs" / "ecms" / "volume_gainers_morning_recheck.csv",
                  [{"TckrSymb": "MORNCO", "MorningStatus": "NEW_MORNING_ENTRY"}])
        write_csv(morning_root / "ecms-morning" / "outputs" / "ecms" / "volume_gainers_morning_nse_page.csv",
                  [{"TckrSymb": "MORNCO"}])
        write_json(morning_root / "ecms-morning" / "outputs" / "ecms" / "volume_gainers_morning_summary.json",
                   {"status": "PASS", "scan_date_ist": "2026-12-03"})
        write_json(morning_root / "ecms-morning" / "outputs" / "ecms" / "ecms_execution_status.json",
                   {"status": "SUCCESS", "mode": "MORNING"})
        morning_run = {**self.run, "id": 124, "updated_at": "2026-12-03T03:50:00Z"}
        publish_ecms(morning_root, self.data, morning_run)
        latest = json.loads((self.data / "ecms" / "latest.json").read_text(encoding="utf-8"))
        self.assertEqual(latest["tables"]["eod_research"][0]["TckrSymb"], "EODCO")
        self.assertEqual(latest["tables"]["morning_research"][0]["TckrSymb"], "MORNCO")
        self.assertEqual(latest["run"]["mode"], "MORNING")

    def test_ecms_skipped_scan_does_not_replace_previous_success(self):
        good = self.artifacts / "good" / "outputs" / "ecms"
        write_csv(good / "volume_gainers_eod_research.csv", [{"TckrSymb": "GOODCO"}])
        write_json(good / "volume_gainers_eod_summary.json", {"status": "PASS", "eod_date_ist": "2026-12-02"})
        write_json(good / "ecms_execution_status.json", {"status": "SUCCESS", "mode": "EOD"})
        publish_ecms(self.artifacts, self.data, self.run)
        skipped_root = self.root / "skipped"
        write_json(skipped_root / "ecms" / "ecms_execution_status.json",
                   {"status": "SKIPPED", "mode": "EOD", "reason": "NOT_OFFICIAL_NSE_SESSION_SCAN_SLOT"})
        skipped_run = {**self.run, "id": 125}
        publish_ecms(skipped_root, self.data, skipped_run)
        latest = json.loads((self.data / "ecms" / "latest.json").read_text(encoding="utf-8"))
        self.assertEqual(latest["data_status"]["status"], "STALE")
        self.assertEqual(latest["tables"]["eod_research"][0]["TckrSymb"], "GOODCO")


if __name__ == "__main__":
    unittest.main()

    def test_nse_publishes_durable_signal_and_outcome_history(self):
        report = self.artifacts / "nse-v8-reports-123" / "outputs" / "v8_eod_watchlist.csv"
        write_csv(report, [{"TckrSymb": "ABC", "EODWatchlistStatus": "WATCH"}])
        signal_log = self.root / "signal_log.csv"
        outcomes = self.root / "signal_outcomes.csv"
        write_csv(signal_log, [{"EODDate": "2026-12-01", "TckrSymb": "ABC", "V8Score": "80"}])
        write_csv(outcomes, [{"EODDate": "2026-12-01", "TckrSymb": "ABC", "HorizonSessions": "5",
                              "OutcomeStatus": "COMPLETE", "CloseReturnPct": "2.5"}])
        publish_nse(self.artifacts, self.data, self.run, signal_log, outcomes)
        latest = json.loads((self.data / "nse-v8" / "latest.json").read_text(encoding="utf-8"))
        self.assertEqual(latest["tables"]["signal_history"][0]["TckrSymb"], "ABC")
        self.assertEqual(latest["tables"]["signal_outcomes"][0]["CloseReturnPct"], "2.5")
        self.assertTrue(any("signal_log.csv" in item["name"] for item in latest["files"]))

    def test_ecms_unknown_mode_without_artifact_preserves_last_good_data(self):
        good = self.artifacts / "good" / "outputs" / "ecms"
        write_csv(good / "volume_gainers_eod_research.csv", [{"TckrSymb": "GOODCO"}])
        write_json(good / "volume_gainers_eod_summary.json", {"status": "PASS", "eod_date_ist": "2026-12-02"})
        write_json(good / "ecms_execution_status.json", {"status": "SUCCESS", "mode": "EOD"})
        publish_ecms(self.artifacts, self.data, self.run)
        publish_ecms(self.root / "empty-artifacts", self.data, {**self.run, "id": 126})
        latest = json.loads((self.data / "ecms" / "latest.json").read_text(encoding="utf-8"))
        self.assertEqual(latest["data_status"]["status"], "STALE")
        self.assertEqual(latest["tables"]["eod_research"][0]["TckrSymb"], "GOODCO")

