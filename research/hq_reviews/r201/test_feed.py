from pathlib import Path
import sys, unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r201 import feed as f


class Inputs(unittest.TestCase):
    def test_limit(self):
        for s in f.signals():
            d, p = s["d"], s["safe"]

            def cost(u):
                return (2 * d * u - s["mid2"] * d) * f.DEN + 2 * f.FEE * u

            self.assertLessEqual(cost(p), 10 * s["mid2"])
            self.assertGreater(cost(p + d), 10 * s["mid2"])
            self.assertNotIn("shares", s)
            self.assertNotIn("arrival_ns", s)

    def test_rows(self):
        pairs = list(f.cases())
        self.assertEqual(len(pairs), 864)
        self.assertEqual(sum(r["tail"] for r in pairs), 116)
        self.assertEqual(sum(bool(r["n"]) for r in pairs), 285)
        for key, rows in f.groups():
            for a, b in zip(rows, rows[1:]):
                for field in ("q0", "q10", "q_hi"):
                    self.assertEqual(a[field], min(a["shares"], b[field]))
                self.assertLessEqual(a["n"], b["n"])
                self.assertLessEqual(a["ticks"], b["ticks"])
                if a["n"] == b["n"]:
                    self.assertEqual(a["ticks"], b["ticks"])

    def test_example(self):
        r = next(c for c in f.cases() if c["id"] == "AMZN-36000-BUY-2000-0")
        self.assertEqual(
            (r["safe"], r["q0"], r["n"], r["ticks"]), (22441, 119, 791, 11250)
        )
        for change in (dict(g10=r["g10"] + 1), dict(safe=22442), dict(arrival_ns=0)):
            with self.assertRaises(ValueError):
                f.validate(dict(r, **change))


if __name__ == "__main__":
    unittest.main()
