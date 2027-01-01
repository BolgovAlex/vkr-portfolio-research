import sys, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r199 import feed as f


class Cases(unittest.TestCase):
    def test_scales(self):
        rows = list(f.cases())
        self.assertEqual(len(rows), 36)
        s = next(s for k, s, r in rows if k == "B/full/0")
        p = f.evaluate(s, 0, f.initial(s))
        self.assertEqual(p["reserve"], 651835492)
        self.assertEqual(p["free"], 770000000 - p["reserve"])
        self.assertEqual(s["claims"], 139844036)
        self.assertEqual(s["old"], {"TEST_A": 9})
        self.assertTrue(p["ok"])
        self.assertEqual(f.evaluate(s, 100, {}, f.CENT)["nav"], s["nav"] + f.CENT)

    def test_event_boundary(self):
        s = next(s for k, s, r in f.cases() if k == "B/full/0")
        with self.assertRaisesRegex(ValueError, "STOP"):
            f.evaluate(s, 100, {"TEST_C": 34})
        with self.assertRaisesRegex(ValueError, "STOP"):
            f.evaluate(dict(s, cash=s["cash"] + s["claims"]), 100, {})
        with self.assertRaisesRegex(ValueError, "STOP"):
            f.evaluate(dict(s, close={}), 100, {})
        with self.assertRaisesRegex(ValueError, "STOP"):
            f.evaluate(s, 100, {}, 1)
        with self.assertRaisesRegex(ValueError, "UNKNOWN"):
            f.evaluate(s, 100, None)


if __name__ == "__main__":
    unittest.main()
