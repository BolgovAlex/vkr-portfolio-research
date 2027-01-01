import sys, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r198 import feed as f


class Cases(unittest.TestCase):
    def test_book(self):
        states = dict(f.cases())
        self.assertEqual(len(states), 9)
        s = states["B/full"]
        self.assertEqual(s["nav"], 1_000 * f.USD)
        self.assertEqual(s["sales"]["TEST_A"]["net"], 19974006)
        self.assertEqual(f.positions(s, "SALES"), {"TEST_A": 9})
        self.assertEqual(f.positions(s, "HOLD"), s["old"])
        self.assertEqual(f.positions(f.reduced(s, {}), "DONE"), f.positions(s, "SALES"))
        self.assertEqual(f.reduced(s, {"TEST_C": 3})["buys"]["TEST_C"]["net"], -9002700)
        self.assertEqual(s["buys"]["TEST_C"]["qty"], 33)
        self.assertFalse(f.trades(states["B/none"], "DONE"))

    def test_boundary(self):
        s = dict(f.cases())["B/full"]
        with self.assertRaisesRegex(ValueError, "STOP"):
            f.reduced(s, {"TEST_C": 34})
        with self.assertRaisesRegex(ValueError, "UNKNOWN"):
            f.validate(dict(s, dividends={}))
        with self.assertRaisesRegex(ValueError, "STOP"):
            f.validate(dict(s, credits={"71/D/TEST_B": 1}))


if __name__ == "__main__":
    unittest.main()
