"""Адресные проверки различий формата и границы расчета"""
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import handoff as h
import gates


class Transfer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pins = h.pins()

    def test_orders(self):
        path = h.pilot.PILOT / "full/packets.csv"
        raw = h.rows(h.L / "orders.csv")
        clean = [h.canonical(row, ["signal_mark_usd"]) for row in raw]

        def accept(records):
            return h.engine.verify_packets(h.ROOT, (h.ROOT / path).read_bytes(), self.pins[str(path)], records)

        self.assertEqual([(r["model"], r[h.SID], r["signal_mark_usd"]) for r, c in zip(raw, clean) if r != c],
                         [("H", "CUSIP.209115104", "94.0"), ("M", "CUSIP.209115104", "94.0")])
        self.assertTrue(accept(clean))
        for bad in [raw, clean[:-1], clean + clean[:1], [dict(clean[0], signed_order="1")] + clean[1:]]:
            with self.assertRaises(h.engine.Stop):
                accept(bad)

    def test_cut(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            feed = h.transfer(path, "prefix", self.pins)
            self.assertEqual(max(feed.dates), h.JAN)
            self.assertFalse((path / h.pilot.R21 / h.JAN / "closes.csv").exists())
            self.assertFalse((path / h.pilot.R21 / h.JAN / "events.csv").exists())
            events = h.rows(path / h.pilot.PILOT / "prefix/events.csv")
            self.assertEqual(len(events), 21)
            self.assertEqual(h.pilot.PILOT_END > max(r["date"] for r in events), True)

    def test_settlement(self):
        dates = gates.timing()
        self.assertEqual([r["both_by_boundary"] for r in dates], [1] * 12)
        self.assertEqual([r["sessions_available_earlier"] for r in dates], [1] * 12)
        self.assertEqual(sum(r["boundary_type"] == "SIGNAL" for r in dates), 11)
        with self.assertRaises(ValueError):
            gates.october([dict(signal="2020-09-30", execution="2020-10-08")])

    def test_cash_flags(self):
        tests = gates.cash_checks()
        self.assertEqual(len(tests), 26)
        excluded = [r for r in tests if r["possible_stock"] == "0" and not r["isolated_quantity"]]
        self.assertEqual(len(excluded), 10)
        self.assertEqual((excluded[0]["symbol"], excluded[0]["date"]), ("DTE", "2020-03-13"))
        self.assertEqual({r["gate"] for r in tests}, {"STOP"})

    def test_open_zero(self):
        item, = gates.pfe()
        self.assertEqual((item["amount_usd"], item["open_records"], item["gate"]), (0, 1, "STOP"))


if __name__ == "__main__":
    unittest.main()
