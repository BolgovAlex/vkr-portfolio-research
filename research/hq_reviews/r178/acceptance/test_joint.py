import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from joint import feed, omit, minimum_sets, select


class Gates(unittest.TestCase):
    def test_partial(self):
        s = feed.series("H-M", 270)
        with self.assertRaises(ValueError):
            omit(s, [2019])
        self.assertEqual(omit(s, range(1997, 2019)), s[-1].ratio)
        with self.assertRaises(ValueError):
            omit(s[:-1], range(1997, 2019))

    def test_minimum(self):
        s = feed.series("H-M", 270)
        self.assertEqual(minimum_sets(s, 1)["changes"], [])
        sets = minimum_sets(s, 2)
        self.assertEqual(sets["possible"], 231)
        self.assertEqual(len(sets["changes"]), 5)
        self.assertTrue(
            all(2009 in x["years"] and x["sign"] == -1 for x in sets["changes"])
        )

    def test_history(self):
        self.assertEqual(select("H-M", 270, 2019, 2019)["months"], 6)
        with self.assertRaises(ValueError):
            select("H-M", 270, 2019, 2020)
        self.assertEqual(select("H-M", 300, 2020, 2020)["phase"], "FLAT")
        self.assertEqual(select("H-M", 270, 2001, 2004)["ratio"], (1, 1))


if __name__ == "__main__":
    unittest.main()
