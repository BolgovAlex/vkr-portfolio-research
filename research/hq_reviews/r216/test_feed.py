"""Ключевые базы двух расчетов и граница последней оценки"""

import unittest, sys
from pathlib import Path
from fractions import Fraction as Q

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r216 import feed as f


class History(unittest.TestCase):
    def test_calendar(self):
        rows = f.cases()
        self.assertEqual(len(rows), 13)
        self.assertEqual(sum(r["phase"] == "MODEL" for r in rows), 6)
        self.assertTrue(
            all(
                "history" not in r and set(f.targets(r, "B-M")) == {"ORDER"}
                for r in rows[:-1]
            )
        )
        self.assertEqual(rows[-1]["history"]["2020"]["end"], "2020-12-31")
        self.assertEqual(rows[-1]["id"], "2020-12-30")
        self.assertEqual(
            sum(v["scope"] == "STRICT" for v in rows[-1]["history"].values()), 22
        )

    def test_final(self):
        c = f.cases()[-1]
        gap, v = f.linear(c, "B-M")
        self.assertEqual(gap, 4088865711)
        self.assertEqual(sum(v.values()), -40388500000)
        self.assertTrue(Q("1.02617") < f.targets(c, "B-M")["YEAR"] < Q("1.02618"))
        self.assertGreater(gap, Q(1, 100) * sum(map(abs, v.values())))
        self.assertEqual(f.linear(c, "H-M")[0], 255762367)

    def test_common_price(self):
        c = dict(
            books={
                "B": dict(shares={"x": 2}, nav=16),
                "M": dict(shares={"x": 2}, nav=12),
            },
            prices={"x": 5},
        )
        self.assertEqual(f.linear(c, "B-M"), (4, {"x": 0}))
        self.assertEqual(f.linear(c, "B-M", Q(3, 2)), (-2, {"x": -5}))


if __name__ == "__main__":
    unittest.main()
