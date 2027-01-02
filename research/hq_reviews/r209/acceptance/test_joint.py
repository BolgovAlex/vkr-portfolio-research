from fractions import Fraction as F
from pathlib import Path
import sys, unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from r209 import feed
from r209.acceptance import app


class Joint(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = feed.load()
        cls.c = feed.case(cls.data, "B-H", feed.ALL)

    def test_zero_and_ten(self):
        z = app.assess(self.c, 0)
        self.assertTrue(z["both"])
        self.assertEqual(z["price"]["low"], 3833103344)
        self.assertEqual(z["price"]["high"], z["price"]["delta"])
        r = app.assess(self.c, 10)
        self.assertFalse(r["both"])
        self.assertEqual(r["price"]["margin"], 3250570425)
        self.assertEqual(r["cash"]["B"]["first_short"], "2020-04-30")

    def test_first_deficit(self):
        b = F(4375, 947)
        self.assertTrue(app.assess(self.c, b - F(1, 10**9))["funded_everywhere"])
        self.assertEqual(app.assess(self.c, b)["cash"]["B"]["min_slack"], -280545)

    def test_negative(self):
        r = app.assess(feed.case(self.data, "B-M", feed.LATE), 10)
        self.assertEqual(r["price"]["margin"], -r["price"]["high"])
        self.assertLess(r["price"]["margin"], 0)

    def test_bad_tick(self):
        key = next(iter(self.c["groups"]))
        with self.assertRaises(ValueError):
            app.audit(self.c, 0, {key: 1})


if __name__ == "__main__":
    unittest.main()
