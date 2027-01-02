"""Ключевой контроль B-M и границы времени"""

from decimal import Decimal as D
from pathlib import Path
import sys, unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r215 import feed as f


class History(unittest.TestCase):
    def test_primary(self):
        c = f.cases()[0]
        self.assertEqual(c["id"], "STRICT")
        z = f.compare(c, "B-M")
        self.assertTrue(D("-77227.09") < z["delta_usd"] < D("-77227.08"))
        self.assertTrue(D("-8.364") < z["mean_bp"] < D("-8.363"))
        self.assertGreater(z["dd_pp"], 5)
        self.assertGreater(z["turn_pp"], 25)
        self.assertNotIn("B-M", c["direct"])

    def test_periods(self):
        x, y = f.cases()
        for b in f.BOOKS:
            p = x["books"][b]["marks"]
            q = y["books"][b]["marks"]
            self.assertEqual(p[:-1], q[:23])
            self.assertEqual((len(p), len(q)), (24, 26))
            self.assertEqual((p[-1]["months"], p[-1]["date"]), (6, "2019-06-28"))
            self.assertEqual(q[23]["months"], 12)
            self.assertTrue(all(m["substitutions"] == 0 for m in p))

    def test_routes(self):
        for c in f.cases():
            for pair, path in f.ROUTES.items():
                direct = sum(
                    sign * D(c["direct"][k]["components"]["total_bps"])
                    for k, sign in path.items()
                )
                self.assertLess(
                    abs(f.compare(c, pair)["total_log_bp"] - direct), D("1e-7")
                )
        with self.assertRaises(ValueError):
            f.relative(0, 100, 270)


if __name__ == "__main__":
    unittest.main()
