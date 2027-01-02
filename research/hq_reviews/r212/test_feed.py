from decimal import Decimal as D
from pathlib import Path
import sys, unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r212 import feed as f


class Tests(unittest.TestCase):
    def test_control(self):
        for c in f.cases():
            for side in ("left", "right"):
                d = c[side]
                zero = d["bands"]["0"]
                self.assertLessEqual(D(zero["nav_lo"]), D(d["archive"]["FREE"]["nav"]))
                self.assertGreaterEqual(
                    D(zero["nav_hi"]), D(d["archive"]["FREE"]["nav"])
                )
                raw = f.limit(D(d["turnover"]), c["months"], 3)
                self.assertEqual(raw["lo"], raw["hi"])
                self.assertEqual(raw["lo"], 0)

    def test_zero_and_edges(self):
        for bp in f.RATES:
            self.assertEqual(f.limit(D(0), 270, bp)["hi"], 0)
        with self.assertRaises(ValueError):
            f.limit(D("2.001"), 1, 10)

    def test_first_purchase_and_sale(self):
        # Один синтетический вход и полный выход без изменения цены
        for bp in f.RATES:
            g = f.G
            z = D(bp) / f.BP
            for y in (D(".8"), D(1)):
                before = 1 / (1 + g * y)
                after = 1 / (1 + z * y)
                for t, ratio in (
                    (before * y, after / before),
                    (y, (1 - z * y) / (1 - g * y)),
                ):
                    b = f.limit(t, 1, bp)
                    self.assertLessEqual(b["lo"] - D("1e-22"), ratio.ln())
                    self.assertGreaterEqual(b["hi"] + D("1e-22"), ratio.ln())


if __name__ == "__main__":
    unittest.main()
