import hashlib
from pathlib import Path
import unittest

from . import open_exposure
from .compare import compare


def signal(key, start, end="", result="", **changes):
    def time(value):
        return "2026-12-08T" + value + "Z" if value else ""

    row = dict(id=key, pair="USDJPY", direction="BUY", timeframe="M15",
               entry_price="160." + key, stop_loss="159", take_profit="161",
               created_at=time(start), closed_at=time(end), result_pips=result,
               status="CLOSED" if end else "ACTIVE")
    row.update(changes)
    return row


class ShadowTests(unittest.TestCase):
    def test_candidate_exact_copy(self):
        blob = Path(open_exposure.__file__).read_bytes().replace(b"\r\n", b"\n")
        self.assertEqual(hashlib.sha256(blob).hexdigest(),
                         "08bcd01cfb7117de6a6cbbb3fe7c2a7425cf4cbee5c6318f336b7d13d96eb6c7")

    def test_blocked_close_cannot_release_and_snapshot_is_repeatable(self):
        rows = [signal("1", "12:45", "17:00", "24.1"),
                signal("2", "13:45", "16:00", "-14.3"),
                signal("3", "16:15", "18:00", "23.1"),
                signal("4", "17:15", "19:00", "-2")]
        report = compare(reversed(rows), "0.5")
        self.assertEqual(compare(rows, "0.5"), report)
        self.assertEqual(report["blocked"], 2)
        self.assertEqual(report["completed_overlap_clusters"], 1)
        self.assertEqual(report["removed_losses_pips"], "-14.3")
        self.assertEqual(report["removed_gains_pips"], "23.1")
        self.assertEqual(report["baseline"]["gross_pips"], "30.9")
        self.assertEqual(report["shadow"]["modeled_net_pips"], "21.1")
        self.assertEqual(report["shadow"]["realized_drawdown_pips"], "2.5")
        self.assertEqual(report["peak_active"], {"baseline": 2, "shadow": 1})

    def test_retry_and_pending(self):
        rows = [signal("1", "12:00"),
                signal("2", "12:01", "12:02", "1", entry_price="160.1"),
                signal("3", "12:03")]
        result = compare(rows)
        self.assertEqual(result["retries"], 1)
        self.assertEqual(result["blocked"], 1)
        self.assertEqual(result["pending"], 2)
        self.assertEqual(result["shadow"]["closed"], 0)
        self.assertIsNone(result["shadow"]["win_pct"])

    def test_scopes_and_cancel(self):
        rows = [signal("1", "12:00", "12:15", "0", status="CANCELLED"),
                signal("2", "12:00", direction="SELL", stop_loss="161", take_profit="159"),
                signal("3", "12:00", pair="EURUSD"),
                signal("4", "12:16")]
        result = compare(rows)
        self.assertEqual(result["peak_active"]["shadow"], 3)
        self.assertEqual(result["blocked"], 0)
        self.assertEqual(result["baseline"]["closed"], 0)

    def test_simultaneous_closes_are_one_drawdown_step(self):
        report = compare([signal("1", "12:00", "13:00", "-10"),
                          signal("2", "12:01", "13:00", "12")])
        self.assertEqual(report["baseline"]["realized_drawdown_pips"], "0")
        self.assertEqual(report["shadow"]["realized_drawdown_pips"], "10")

    def test_reject_ambiguous_or_invalid_history(self):
        one = signal("1", "12:00", "13:00", "2")
        for rows in ([], [one, one], [one, signal("2", "13:00")],
                     [one, signal("2", "12:00")], [dict(one, result_pips="NaN")],
                     [dict(one, created_at="2026-12-08T12:00")],
                     [dict(one, status="ACTIVE")], [dict(one, closed_at=one["created_at"])],
                     [dict(one, status="WATCHLIST")]):
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                compare(rows)

    def test_expired_active_slot_requires_review(self):
        with self.assertRaisesRegex(ValueError, "hard expiry"):
            compare([signal("1", "12:00"),
                     signal("2", "12:01", created_at="2026-12-15T12:00Z")])
