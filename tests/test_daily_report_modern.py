from __future__ import annotations

import importlib.util
import unittest
import json
from tempfile import TemporaryDirectory
from pathlib import Path


HERE = Path(__file__).resolve().parents[1]
MODULE_PATH = HERE / "tools" / "daily_report_modern.py"


def load_module():
    spec = importlib.util.spec_from_file_location("daily_report_modern_test", MODULE_PATH)
    module = importlib.util.module_from_spec(spec)
    if spec.loader is None:
        raise RuntimeError("missing loader")
    spec.loader.exec_module(module)
    return module


report = load_module()


class DailyReportModernTests(unittest.TestCase):
    def test_clean_zero_signal_day_is_explicit(self):
        alerts = []
        for pair in ("EURUSD", "GBPUSD", "USDJPY"):
            alerts.append(
                {
                    "pair": pair,
                    "tf": "M15",
                    "direction": "HOLD",
                    "score": 0.0,
                    "confidence": 40.0,
                    "entry": "0",
                    "sl": "0",
                    "tp": "0",
                    "rejected": True,
                    "filter_reasons": "score<65",
                }
            )
        events = [
            {
                "component": "watcher",
                "event_type": "component",
                "status": "completed",
                "market_reason": "MARKET_OPEN",
                "cycle_id": "cycle-1",
            }
        ]
        events.extend(decision(pair, "cycle-1") for pair in report.PAIRS)
        health = {
            "lifecycle": "RUNNING",
            "process_liveness": True,
            "release_git_sha": "e9e6bc31b1a0bba74a9947060372f7bd19ddaac3",
            "runtime_instance_id": "0eed0f3e-936f-4db8-be3c-41d4ceab83d6",
        }
        rendered = report.build_report(
            day="2026-09-11", alerts=alerts, events=events, health=health
        )
        self.assertIn("📊 BOTA · DAILY MARKET REPORT", rendered)
        self.assertIn("EUR/USD · 1/1 evaluated · 0 stale", rendered)
        self.assertIn("GBP/USD · 1/1 evaluated · 0 stale", rendered)
        self.assertIn("USD/JPY · 1/1 evaluated · 0 stale", rendered)
        self.assertIn(
            "0 signals. All recorded cycles had coverage for all three pairs.", rendered
        )
        self.assertIn("BOTA • STATUS: NORMAL", rendered)

    def test_incomplete_collection_never_claims_clean_zero_signal_day(self):
        rendered = report.build_report(
            day="2026-09-11",
            alerts=[],
            events=[],
            health={"lifecycle": "RUNNING", "process_liveness": True},
        )
        self.assertNotIn(
            "0 signals. All recorded cycles had coverage for all three pairs.", rendered
        )
        self.assertIn("REVIEW REQUIRED", rendered)

    def test_weekend_zero_scan_day_is_market_closed_not_review_required(self):
        rendered = report.build_report(
            day="2026-10-10",
            alerts=[],
            events=[],
            health={
                "lifecycle": "RUNNING",
                "process_liveness": True,
                "release_git_sha": "4424518e7b42ecf2a070967d626a9ac86bf04d53",
                "runtime_instance_id": "71c3cc1e-a1be-4bc6-8a23-3738eb70ba35",
            },
        )
        self.assertIn("Market-open watcher cycles: 0", rendered)
        self.assertIn(
            "No trading signal evaluation required.",
            rendered,
        )
        self.assertIn("All 3 pairs observed: N/A (market closed)", rendered)
        self.assertIn("Runtime issues: None observed", rendered)
        self.assertIn("BOTA • STATUS: MARKET CLOSED", rendered)
        self.assertNotIn("REVIEW REQUIRED", rendered)

    def test_weekday_zero_scan_day_still_requires_review(self):
        rendered = report.build_report(
            day="2026-10-12",
            alerts=[],
            events=[],
            health={"lifecycle": "RUNNING", "process_liveness": True},
        )
        self.assertIn("BOTA • STATUS: REVIEW REQUIRED", rendered)
        self.assertIn("no market-open watcher completion", rendered)
        self.assertIn("missing pair activity: EURUSD, GBPUSD, USDJPY", rendered)
        self.assertNotIn("BOTA • STATUS: MARKET CLOSED", rendered)

    def test_qualified_setup_is_deduplicated_across_repeated_cycles(self):
        signal = {
            "pair": "GBPUSD",
            "tf": "M15",
            "direction": "SELL",
            "score": 75.0,
            "tier": "GREEN",
            "confidence": 75.0,
            "entry": "1.35000",
            "sl": "1.35100",
            "tp": "1.34800",
            "rejected": False,
            "filter_reasons": "",
        }
        alerts = [signal.copy(), signal.copy()]
        for pair in ("EURUSD", "USDJPY"):
            alerts.append(
                {
                    "pair": pair,
                    "tf": "M15",
                    "direction": "HOLD",
                    "score": 0.0,
                    "confidence": 40.0,
                    "entry": "0",
                    "sl": "0",
                    "tp": "0",
                    "rejected": True,
                    "filter_reasons": "score<65",
                }
            )
        events = [
            {
                "component": "watcher",
                "event_type": "component",
                "status": "completed",
                "market_reason": "MARKET_OPEN",
                "cycle_id": "cycle-1",
            }
        ]
        health = {"lifecycle": "RUNNING", "process_liveness": True}
        rendered = report.build_report(
            day="2026-09-11", alerts=alerts, events=events, health=health
        )
        self.assertIn("Actionable setups: 1", rendered)
        self.assertIn("Actionable · 0 BUY · 1 SELL", rendered)


def decision(pair, cycle, stale=False):
    return dict(event_type="decision", cycle_id=cycle, pair=pair,
                outcome="candle_stale" if stale else "filter_rejected",
                alerts_csv_persisted=not stale)


class CoverageTests(unittest.TestCase):
    def render(self, rows, events, directory=None):
        return report.build_report(day="2026-12-24", health={"lifecycle": "RUNNING"},
                                   alerts=rows, events=events, shadow_directory=directory)

    def fixture(self, n, gaps=()):
        rows, events = [], []
        for i in range(n):
            events.append(dict(component="watcher", event_type="component",
                               status="completed", market_reason="MARKET_OPEN",
                               cycle_id=str(i)))
            for pair in report.PAIRS:
                stale = pair == "EURUSD" and i in gaps
                events.append(decision(pair, str(i), stale))
                if not stale:
                    rows.append(dict(pair=pair, direction="HOLD", rejected=True))
        return rows, events

    def test_december_24(self):
        rows, events = self.fixture(156, (15, 16, 17))
        events.append(decision("EURUSD", "16", True))
        text = self.render(rows, events)
        self.assertIn("EUR/USD · 153/156 evaluated · 3 stale", text)
        self.assertIn("USD/JPY · 156/156 evaluated · 0 stale", text)
        self.assertIn("REVIEW REQUIRED", text)
        self.assertNotIn("All recorded cycles", text)

    def test_duplicate_decision_does_not_cover_missing_cycle(self):
        rows, events = self.fixture(2)
        events[-1] = events[3]
        text = self.render(rows, events)
        self.assertIn("USD/JPY · 1/2 evaluated · 0 stale", text)
        self.assertIn("REVIEW REQUIRED", text)

    def test_december_23_watchlists(self):
        rows, events = self.fixture(3)
        for i, score in [(0, 70.5), (1, 73.7), (6, 72.5)]:
            rows[i].update(direction="SELL", rejected=False, tf="M15", tier="YELLOW",
                           score=score, entry="1", sl="2", tp="0.5")
            events.append(dict(event_type="decision", pair=rows[i]["pair"],
                               server_epoch=i, telegram_result="sent"))
        text = self.render(rows, events)
        self.assertIn("Actionable setups: 0", text)
        self.assertIn("Watchlist setups: 3", text)
        self.assertIn("Watchlist · 0 BUY · 3 SELL", text)
        self.assertIn("Telegram confirmations (all alerts): 3", text)
        self.assertIn("STATUS: NORMAL", text)

    def test_tier_from_csv_and_legacy_fallback(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "alerts.csv"
            row = "2026-12-24T10:00:00Z,EURUSD,M15,SELL,81,81,1,2,0.5,Yahoo,false,,reason"
            path.write_text(row + "," * 10 + "YELLOW,NY,high\n" + row + "\n")
            data = report.read_alerts(path, "2026-12-24")
            self.assertEqual([r["tier"] for r in data], ["YELLOW", ""])
            text = self.render(data, [])
            self.assertIn("unclassified setups: 1", text)
            self.assertIn("Watchlist setups: 1", text)
            self.assertIn("Actionable setups: 0", text)

    def test_delivery_failure(self):
        rows, events = self.fixture(1)
        events.append(dict(event_type="decision", telegram_result="failed"))
        self.assertIn("REVIEW REQUIRED", self.render(rows, events))

    def test_shadow_summary_has_no_private_fields(self):
        with TemporaryDirectory() as tmp:
            directory = Path(tmp)
            path = directory / "2026-12-24.json"
            rows, events = self.fixture(1)
            data = dict(start="2026-12-17T18:00:01Z", observed="2026-12-24T00:07:00+00:00",
                        rows=[], state="no_signals", comparison=None)
            path.write_text(json.dumps(data))
            self.assertIn("0 published signals", self.render(rows, events, directory))
            data.update(rows=[{"id": "private-id"}] * 3, state="provisional",
                        comparison=dict(completed_overlap_clusters=1, pending=1, blocked=1))
            path.write_text(json.dumps(data))
            text = self.render(rows, events, directory)
            self.assertIn("as of 00:07 UTC", text)
            self.assertIn("Completed groups: 1", text)
            self.assertNotIn("private-id", text)
            self.assertNotIn("/30", text)

    def test_missing_malformed_and_stale_shadow(self):
        rows, events = self.fixture(1)
        with TemporaryDirectory() as tmp:
            directory = Path(tmp)
            for raw in [None, "{", '{"observed":"2026-12-23T00:07:00Z"}']:
                if raw:
                    (directory / "2026-12-24.json").write_text(raw)
                text = self.render(rows, events, directory)
                self.assertIn("snapshot unavailable", text)
                self.assertNotIn("0 published signals", text)


if __name__ == "__main__":
    unittest.main()
