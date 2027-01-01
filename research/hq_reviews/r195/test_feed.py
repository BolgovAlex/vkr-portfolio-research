import sys
from pathlib import Path
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r195 import feed as f


class TestInputs(unittest.TestCase):
    def test_examples(self):
        rows = f.accounts()
        self.assertEqual(len(set(k for k, *_ in f.cases())), 54)
        self.assertEqual(sum(bool(f.once(s, "caps")) for s in rows.values()), 8)
        self.assertEqual(rows["B/full"]["nav"], 999693544)
        self.assertEqual(f.once(rows["B/full"], "caps"), {"TEST_C": 1})
        self.assertEqual(f.once(rows["M/full"], "exit"), {"TEST_F": 2})

    def test_ticks(self):
        self.assertEqual(f.quote(305, 10), 305)
        self.assertEqual(f.quote(1000, 10), 999)
        self.assertEqual(f.cost(1000, 10), 12997)
        with self.assertRaises(ValueError):
            f.quote(0, 10)

    def test_holdings(self):
        s = f.accounts()["H/half"]
        for x in ({"TEST_A": 11}, {"TEST_B": 0}, {"TEST_C": 1}):
            with self.assertRaises(ValueError):
                f.sells(s, x)
        with self.assertRaisesRegex(ValueError, "UNKNOWN"):
            f.validate({**s, "marks": None})
        with self.assertRaisesRegex(ValueError, "STOP"):
            f.validate({**s, "nav": s["nav"] + 1})


if __name__ == "__main__":
    unittest.main()
