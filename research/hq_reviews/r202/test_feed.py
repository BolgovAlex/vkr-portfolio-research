"""Проверка общего входа до передачи ролям"""

import sys, unittest
from pathlib import Path
from fractions import Fraction as Q

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r202 import feed as f


class Inputs(unittest.TestCase):
    def test_account(self):
        for c in f.cases():
            mult = f.DEN + c["d"] * f.FEE
            self.assertEqual(f.sections(c, c["lo"])[0] * mult, c["amount_lo_micros"])
            self.assertEqual(f.sections(c, c["hi"])[1] * mult, c["amount_hi_micros"])
            if c["tail_possible"]:
                self.assertEqual(f.sections(c, c["q10"]), (c["g10"], c["g10"]))
                self.assertGreater(f.sections(c, c["q10"] + 1)[0], c["g10"])

    def test_time(self):
        marks = f.marks()
        rows = list(f.cases())
        self.assertEqual({c["signal_id"] for c in rows}, set(marks))
        self.assertEqual(sum(marks[c["signal_id"]] is None for c in rows), 72)
        for c in rows:
            self.assertNotIn("next_mid2", c)
            self.assertLess(c["arrival_ns"], c["signal_ns"] + f.HALF_HOUR_NS)
            self.assertEqual(
                marks[c["signal_id"]] is None, c["signal_ns"] == 55800 * 10**9
            )

    def test_units(self):
        for d in (1, -1):
            c = dict(mid2=20000, d=d, shares=100)
            self.assertEqual(f.cost(c, 0, 0, 20002), d * 100)
            self.assertEqual(f.bp(c, f.cost(c, 0, 0, 20002)), d)
            self.assertEqual(f.bp(c, f.cost(c, 100, 1000000, None)), 3)
            self.assertEqual(f.cost(c, 50, 500000, 20001), Q(150 + 25 * d))
            with self.assertRaisesRegex(ValueError, "UNKNOWN"):
                f.cost(c, 0, 0, None)
        self.assertEqual(f.status(10, 10), f.PASS)
        self.assertEqual(f.status(10, 11), f.UNKNOWN)
        self.assertEqual(f.status(11, 11), f.FAIL)


if __name__ == "__main__":
    unittest.main()
