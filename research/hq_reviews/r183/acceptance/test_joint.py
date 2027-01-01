from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from decimal import Decimal

sys.path.insert(0, str(Path(__file__).resolve().parent))
from app import lookup, feed


class Boundaries(unittest.TestCase):
    def test_isolated_signal(self):
        load = feed._load

        def before(name, fields):
            self.assertEqual(name, "signals.csv")
            return load(name, fields)

        with patch.object(feed, "_load", before):
            s = lookup("signal", "1996-12-31")
        self.assertTrue(set(s).isdisjoint(set(feed.OUTCOME) - {"day"}))
        self.assertEqual(s["exited"], 3)
        m = lookup("month", "1997-01-31")
        self.assertEqual((m["exits"], m["missing_exit"]), (5, 5))
        self.assertEqual(Decimal(m["exit_unknown_usd"]), 800)
        self.assertEqual(Decimal(m["stay_unknown_usd"]), 41920)

    def test_version(self):
        raw = feed.HERE / "shared"
        with TemporaryDirectory() as work, patch.object(feed, "HERE", Path(work)):
            shared = Path(work) / "shared"
            shared.mkdir()
            s = shared / "signals.csv"
            s.write_bytes((raw / s.name).read_bytes())
            self.assertEqual(lookup("signal", "1996-12-31")["members"], 500)
            o = shared / "outcomes.csv"
            o.write_bytes(
                (raw / o.name).read_bytes().replace(b",267,5,", b",267,0,", 1)
            )
            with self.assertRaisesRegex(ValueError, "Версия календаря"):
                lookup("summary", None)
            for path in (s, o):
                path.write_bytes(
                    (raw / path.name).read_bytes().replace(b"1997-01-31", b"1997-01-01")
                )
            with self.assertRaisesRegex(ValueError, "Версия календаря"):
                lookup("signal", "1997-01-01")

    def test_calendar(self):
        y = lookup("year", "2019")
        self.assertEqual((y["strict_in"], y["strict_out"]), (7, 6))
        self.assertEqual(y["whole_account"], "STOP")
        d = next(r["after"]["end"] for r in feed.cases() if not r["after"]["exits"])
        self.assertIsNone(lookup("month", d)["exit_missing_pct"])

    def test_selection(self):
        summary = lookup("summary", None)
        g = summary["all"]["index"]
        self.assertEqual(
            (g["known_exit"], g["missing_exit"], g["known_stay"], g["missing_stay"]),
            (78, 568, 132446, 17309),
        )
        self.assertEqual(
            (g["higher"], g["same"], g["lower"], g["no_exits"]), (230, 5, 9, 56)
        )
        self.assertEqual(summary["all"]["money_mean_usd"]["unknown_usd"], "9532.60")
        self.assertEqual(summary["clear_entries"], 11)


if __name__ == "__main__":
    unittest.main()
