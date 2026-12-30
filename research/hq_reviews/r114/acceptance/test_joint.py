from pathlib import Path
import importlib.util
import unittest

spec = importlib.util.spec_from_file_location(
    "r114", Path(__file__).with_name("joint.py")
)
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)


class Joint(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.hist = [r for r in m.read("shared/history.csv") if r["month"] == "1997-01"]
        cls.rows = m.read("shared/labels.csv")
        cls.gaps = m.read("shared/gaps.csv")

    def test_calendar_and_future(self):
        target = "1997-01"
        cut = self.rows[:299]
        full = m.prior(target, self.hist, cut)
        self.assertEqual(full[0]["p60"], 1368)
        self.assertEqual(full[1]["p"]["labels"], 142706)
        self.assertEqual(
            m.prior(target, self.hist, cut + [{"month": "1996-12", "p_label": "bad"}]),
            full,
        )
        self.assertEqual(
            m.prior(target, self.hist, cut[:-1])[1]["p"]["status"], "UNKNOWN"
        )

    def test_eligibility(self):
        e = m.selection.eligible
        self.assertEqual(e(1, True, 60, 60, "p60"), "YES")
        self.assertEqual(e(1, True, 59, 60, "p60"), "NO")
        self.assertEqual(e(1, True, 59, 60, "q60"), "YES")
        self.assertEqual(e(1, True, None, 60, "p60"), "UNKNOWN")
        self.assertEqual(e(0, True, None, None, "all"), "NO")
        with self.assertRaises(ValueError):
            e(1, True, 60, 59, "p60")

    def test_conflicting_signal(self):
        with self.assertRaises(ValueError):
            m.selection.width(self.hist[:2] + self.hist[:1], "all")

    def test_missing_units(self):
        self.assertIsNone(m.ledger.mark("positive", 1, 1, None)["value"])
        self.assertEqual(m.ledger.mark("absent", 0, None, None)["value"], 0)
        self.assertIsNone(m.ledger.mark("absent", 1, None, True)["value"])
        with self.assertRaises(ValueError):
            m.ledger.mark("absent", 1, 12, True)

    def test_no_backfill(self):
        row = next(r for r in self.gaps if r["price"] == "quote" and r["q_lag"] == "0")
        expected = m.at_close(row)
        self.assertEqual(expected[:2], ("QUOTE", "QUOTE_COMPLETE"))
        self.assertEqual(
            expected, m.at_close(dict(row, follow="broken", next_positive="broken"))
        )
        self.assertEqual(
            m.prices.revisit(dict(row, follow="21", next_positive="2"), 1), "NOT_SEEN"
        )

    def test_right_censoring(self):
        row = next(r for r in self.gaps if r["month"] == "2021-12")
        self.assertEqual(m.at_close(row)[0], "UNKNOWN")
        self.assertEqual(m.prices.revisit(row, 21), "CENSORED")
        with self.assertRaises(ValueError):
            m.gap_counts([dict(row, next_positive="1")])
