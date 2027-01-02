from pathlib import Path
import json, sys, unittest
from decimal import Decimal as D

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from r211.acceptance import app, report


class Joint(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = json.loads(
            (Path(__file__).parent / "output/data.json").read_bytes()
        )["cases"]

    def test_selection(self):
        c = self.data["STRICT/B-H"]["summary"]
        self.assertEqual(D(c["r"]).quantize(D(".01")), D("-118474.34"))
        self.assertGreater(D(c["q_fee_min"]), D("14519.55"))
        self.assertLess(D(c["r_max"]), D(c["delta"]))
        self.assertTrue(D(c["turnover_effect"]) > 0 > D(c["paid"]))

    def test_conditional(self):
        a, b = [self.data[p + "/H-M"] for p in ("STRICT", "FLAT")]
        self.assertLess(D(a["summary"]["r_max"]), 0)
        self.assertGreater(D(b["summary"]["r_min"]), 0)
        self.assertEqual([app.segment(x, 2019)["months"] for x in (a, b)], [6, 12])
        with self.assertRaises(ValueError):
            app.segment(a, 2020)

    def test_zero_choice(self):
        row = app.segment(self.data["STRICT/B-H"], 2001)
        self.assertEqual(row["ready"], 0)
        self.assertEqual(D(row["change"]), 0)
        self.assertLess(D(row["delta"]), 0)

    def test_difference(self):
        c = self.data["STRICT/B-H"]
        self.assertIn("-21 558,47", app.message(c, 2013))
        self.assertIn("-21 548,74", app.message(c, 2013))
        self.assertIn("40,12%", app.message(c))
        self.assertIn("28.06.2019", report.plot(c))


if __name__ == "__main__":
    unittest.main()
