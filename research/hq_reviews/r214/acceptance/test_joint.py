"""Критические условия вывода о прогнозах"""

import unittest, sys
from pathlib import Path
from decimal import Decimal as D

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from r214.acceptance import joint as j


class Joint(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        studies = [
            f()
            for f in (j.frontier, j.distances, j.concordance, j.coverage, j.calibration)
        ]
        cls.cases = {
            c["id"]: j.combine(c, [x["cases"][c["id"]] for x in studies])
            for c in j.feed.cases()
        }
        cls.data = dict(cases=cls.cases, areas=studies[0]["summary"]["intersections"])

    def check_at(self, pct, period="STRICT"):
        return j.app.evaluate(self.data, period, "NINE", pct)

    def test_control(self):
        r = self.check_at("40")
        self.assertTrue(D("0.7278") < D(r["minimum_gain_bound_bp"]) < D("0.7279"))
        self.assertFalse(r["observed"])
        self.assertEqual(self.check_at("60")["guarantee"], "PASS")
        self.assertEqual(self.check_at("50", "LATE")["guarantee"], "NO_STRICT_GAIN")
        self.assertEqual(self.check_at("40", "LATE")["guarantee"], "UNKNOWN")

    def test_edge(self):
        self.assertEqual(self.check_at("25.496")["guarantee"], "UNKNOWN")
        self.assertEqual(self.check_at("25.497")["guarantee"], "PASS")
        self.assertEqual(self.check_at("97.321")["guarantee"], "UNKNOWN")
        self.assertEqual(self.check_at("100")["guarantee"], "NO_STRICT_GAIN")
        with self.assertRaises(ValueError):
            self.check_at("-1")

    def test_growth(self):
        c = self.cases["STRICT/EQUAL"]
        self.assertEqual(c["triple"]["total"], dict(low=111, high=111))
        self.assertEqual(c["triple"]["B"], dict(low=40, high=56))
        self.assertEqual(self.check_at("50")["mid_account"], "UNKNOWN")
        self.assertEqual(self.cases["LATE/EQUAL"]["rank_unknown"], 5)


if __name__ == "__main__":
    unittest.main()
