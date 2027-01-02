"""Два сравнения по разным ценам и одно совместное решение"""

from pathlib import Path
import sys, unittest
from fractions import Fraction as Q
from copy import deepcopy

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from r216.acceptance import joint as j


class Closing(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.early, *_, cls.last = j.feed.cases()
        cls.parts = [
            f()["cases"]
            for f in (j.rank.study, j.frontier, j.calendar, j.balances, j.concentration)
        ]
        cls.data = j.combine(cls.last, [v[cls.last["id"]] for v in cls.parts])

    def test_incompatible(self):
        v = j.app.evaluate(self.data, Q(5))
        self.assertTrue(all(Q(v["pairs"][p]["low_usd"]) < 0 for p in ("H-M", "B-M")))
        self.assertEqual(
            {k for k, z in v["orders"].items() if z["result"] == "IMPOSSIBLE"},
            {"MHB", "MBH"},
        )
        self.assertEqual(self.data["pairs"]["B-M"]["reverse"]["500"], 8)

    def test_boundary(self):
        t = j.app.percent("40642891226/7995999700")
        self.assertEqual(t, Q(40642891226, 79959997) / 100)
        with self.assertRaises(j.app.argparse.ArgumentTypeError):
            j.app.percent("1/0")
        for direction, result in ((0, "TIE"), (-1, "IMPOSSIBLE"), (1, "STRICT")):
            v = j.app.evaluate(self.data, t + Q(direction, 10**11))
            self.assertTrue(
                all(v["orders"][k]["result"] == result for k in ("MHB", "MBH"))
            )

    def test_early(self):
        row = j.combine(self.early, [v[self.early["id"]] for v in self.parts])
        self.assertNotIn("r133_2020_excess_bp", j.app.evaluate(row, Q(1)))
        self.assertEqual(set(row["pairs"]["B-M"]["targets"]), {"ORDER"})

    def test_witness(self):
        o = deepcopy(self.parts[0][j.feed.FINAL]["orders"]["MHB"])
        o["shifts_bp"][next(iter(o["shifts_bp"]))] = "0"
        with self.assertRaisesRegex(ValueError, "вектор"):
            j.order(self.last, "MHB", o)


if __name__ == "__main__":
    unittest.main()
