from decimal import Decimal as D
from pathlib import Path
import sys, unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r211 import feed, prepare


class Feed(unittest.TestCase):
    def test_strict(self):
        c = feed.cases()[0]
        self.assertEqual(
            (c["id"], len(c["years"]), c["ready"]), ("STRICT/B-H", 23, 205)
        )
        self.assertEqual(c["years"][-1]["months"], 6)
        gap = D(c["left"]["nav_usd"]) - D(c["right"]["nav_usd"])
        self.assertEqual(gap.quantize(feed.CENT), D("-88503.81"))
        self.assertEqual(feed.logmean(D(1), D(1)), 1)
        self.assertEqual(feed.factors(c["years"][4]), (1, 1))
        self.assertEqual(feed.cases()[3]["years"][22]["months"], 12)

    def test_cannot_use_december_in_june(self):
        a, b = feed.cases()[::3]
        a["years"][-1]["left"]["close"] = b["years"][22]["left"]["close"]
        with self.assertRaisesRegex(ValueError, "капитал"):
            prepare.validate(a)

    def test_component(self):
        c = feed.cases()[1]
        c["years"][0]["log_bp"]["q_first"] = "3000"
        with self.assertRaisesRegex(ValueError, "разложение"):
            prepare.validate(c)


if __name__ == "__main__":
    unittest.main()
