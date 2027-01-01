from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r196 import feed as f


class Inputs(unittest.TestCase):
    def test_existing(self):
        rows = {key: (s, rule, r, x) for key, s, rule, r, x in f.cases()}
        self.assertEqual(len(rows), 72)
        a = rows["H/full/caps/0"]
        self.assertEqual(a[-1], {"TEST_C": 1})
        self.assertEqual(f.evaluate(*a)["nav"], 995154966)
        self.assertEqual(
            sum(f.evaluate(*v)["ok"] for v in rows.values() if v[2] == 0), 18
        )

    def test_limit(self):
        s = dict(
            step=73,
            cash=9000000,
            claims={},
            old={"TEST_A": 1},
            active=["TEST_A"],
            marks={"TEST_A": 100},
            nav=10000000,
        )
        self.assertTrue(f.evaluate(s, "caps", 0, {})["ok"])
        self.assertFalse(f.evaluate(s, "caps", 1, {})["ok"])
        self.assertTrue(f.evaluate(s, "caps", 1, {}, f.CENT)["ok"])
        with self.assertRaises(ValueError):
            f.evaluate(s, "caps", True, {})
        with self.assertRaises(ValueError):
            f.evaluate(s, "caps", 0, {"TEST_A": 2})


if __name__ == "__main__":
    unittest.main()
