from pathlib import Path
import sys, unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from r208 import feed
from r208.acceptance import app


class Joint(unittest.TestCase):
    def test_primary(self):
        z, v, _ = app.compare("B-H", feed.ALL)
        self.assertEqual(z["net"], 3833103344)
        self.assertEqual(z["minimum"], 3)
        self.assertEqual(z["residual"], 2057083619)
        self.assertIn("1 776,02", app.describe(z, v, "CUSIP.713448108"))
        self.assertGreater(z["before_minimum"], 0)
        self.assertLess(z["removed_residual"], 0)

    def test_late(self):
        z, v, d = app.compare("B-H", feed.LATE)
        self.assertEqual(d[0]["date"], "2020-06-12")
        self.assertLess(z["before_cost"], 0)
        self.assertEqual(z["opening"], 3541761767)
        self.assertEqual(z["net"], 291341577)
        self.assertLess(z["residual"], 0)

    def test_transfer(self):
        c = next(c for c in feed.cases() if c["paid_net"] and not c["execution_day"])
        self.assertEqual(app.session(c)["net"], c["price_change"] + c["earned"])
        c["nav"] += c["paid_net"]
        with self.assertRaises(ValueError):
            app.session(c)

    def test_direction(self):
        z, _, _ = app.compare("H-M", feed.LATE)
        self.assertLess(z["net"], 0)
        self.assertEqual(z["minimum"], 1)
        self.assertGreater(z["removed_residual"], 0)
        self.assertNotEqual(z["top"], z["removed"])


if __name__ == "__main__":
    unittest.main()
