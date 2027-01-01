"""Общие проверки учебных примеров перед передачей"""

from pathlib import Path
import sys, unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r204 import feed as f


class Inputs(unittest.TestCase):
    def test_calendar(self):
        for p in f.plans().values():
            self.assertEqual(p["start"], 1000 * f.USD)
            self.assertFalse({"nav", "marks", "approved", "sales", "fills"} & p.keys())
        for row in f.queues().values():
            self.assertFalse({"nav", "marks", "fills"} & row.keys())
        self.assertTrue(all(c["next_step"] == 73 for c in f.cases()))

    def test_variants(self):
        panel = {c["id"]: c for c in f.cases()}
        self.assertEqual(set(panel), {m + "/" + v for m in f.MODELS for v in f.MODES})
        self.assertEqual(panel["B/guard"]["nav"], 1001414259)
        for model in f.MODELS:
            full, half, none = (
                panel[model + "/" + z] for z in ("guard", "guard_half", "guard_none")
            )
            for c in (half, none):
                for name in (
                    "queue",
                    "approved",
                    "sales",
                    "marks",
                    "credits",
                    "dividends",
                ):
                    self.assertEqual(c[name], full[name])
            for k, order in full["approved"].items():
                a = order["a"]
                if a > 0:
                    self.assertEqual(
                        [x["fills"][k]["q"] for x in (full, half, none)], [a, a // 2, 0]
                    )

    def test_fee(self):
        for c in f.cases():
            for r in f.lines(c):
                q = r["q"]
                if not q:
                    self.assertEqual((r["price"], r["fee"], r["net"]), (None, 0, 0))
                else:
                    self.assertEqual(r["price"], r["limit"])
                    self.assertEqual(r["fee"], abs(q) * r["price"] * f.FEE_BP)
                    self.assertEqual(r["net"], -q * r["price"] * f.CENT - r["fee"])


if __name__ == "__main__":
    unittest.main()
