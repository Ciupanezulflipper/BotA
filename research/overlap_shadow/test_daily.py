import io
import json
from contextlib import redirect_stderr
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from . import daily

NOW = daily.instant("2026-12-18T00:07:00Z")
ACTIVE = dict(id="1", pair="USDJPY", direction="BUY", timeframe="M15",
              entry_price=162.036, stop_loss=161.90701, take_profit=162.29399,
              created_at="2026-12-17T18:15:05.001+00:00", status="ACTIVE",
              closed_at=None, result_pips=None)
CLOSED = dict(ACTIVE, status="CLOSED", closed_at="2026-12-18T01:00:00Z",
              result_pips=-12.9)
TOMORROW = NOW + timedelta(days=1)


class DailyTests(unittest.TestCase):
    def test_reads_only_named_setting(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "settings"
            path.write_text("OTHER=unused\nexport SUPABASE_SERVICE_KEY='fixture'\n")
            self.assertEqual(daily.service_key(path), "fixture")

    @patch.object(daily, "service_key", return_value="fixture")
    @patch.object(daily.http.client, "HTTPSConnection")
    def test_get_only_and_truncation(self, connection, _key):
        client = connection.return_value
        response = client.getresponse.return_value
        response.status = 200
        response.read.return_value = json.dumps([ACTIVE]).encode()
        response.getheader.return_value = "0-0/1"
        self.assertEqual(daily.fetch(), [ACTIVE])
        method, url = client.request.call_args.args
        self.assertEqual(method, "GET")
        self.assertTrue(url.startswith("/rest/v1/signals?"))
        self.assertNotIn("fixture", url)
        client.close.assert_called_once()
        for status, value in [(200, "0-0/2"), (206, "0-0/2"), (401, None), (200, None)]:
            response.status = status
            response.getheader.return_value = value
            with self.assertRaises(daily.Incomplete):
                daily.fetch()
        response.status = 200
        response.read.return_value = b"[]"
        response.getheader.return_value = "*/0"
        self.assertEqual(daily.fetch(), [])

    def test_empty_day_is_not_a_zero_return(self):
        result = daily.report([], NOW)
        self.assertEqual(result["state"], "no_signals")
        self.assertIsNone(result["comparison"])

    def test_start_and_future_guards(self):
        for row in [dict(ACTIVE, created_at="2026-12-17T17:59:00Z"), CLOSED,
                    dict(ACTIVE, result_pips=5)]:
            with self.assertRaises(daily.Incomplete):
                daily.report([row], NOW)

    def test_daily_archive_and_later_closure(self):
        with TemporaryDirectory() as tmp:
            directory = Path(tmp)
            daily.save([ACTIVE], NOW, directory)
            first = directory / "2026-12-18.json"
            original = first.read_bytes()
            self.assertEqual(daily.save([ACTIVE], NOW, directory), "already captured")
            self.assertEqual(json.loads(original)["comparison"]["pending"], 1)
            daily.save([CLOSED], TOMORROW, directory)
            second = json.loads((directory / "2026-12-19.json").read_text())
            self.assertEqual(second["comparison"]["shadow"]["gross_pips"], "-12.9")
            self.assertEqual(first.read_bytes(), original)
            self.assertEqual(len(list(directory.iterdir())), 2)

    def test_failed_comparison_preserves_prior(self):
        with TemporaryDirectory() as tmp:
            directory = Path(tmp)
            daily.save([CLOSED], TOMORROW, directory)
            for rows in [[], [dict(CLOSED, result_pips=4)], [ACTIVE]]:
                with self.assertRaises(daily.Incomplete):
                    daily.save(rows, TOMORROW + timedelta(days=1), directory)
            self.assertEqual(len(list(directory.iterdir())), 1)

    @patch.object(daily, "fetch", side_effect=ValueError("private response"))
    def test_no_response_disclosure(self, _fetch):
        errors = io.StringIO()
        with patch.object(daily.os, "umask"), redirect_stderr(errors):
            self.assertEqual(daily.main(), 1)
        self.assertNotIn("private", errors.getvalue())
