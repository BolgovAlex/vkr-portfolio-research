import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r133 import feed


class Checks(unittest.TestCase):
    def test_edge(self):
        f = {
            "span": [0, 1, 2],
            "nominal": [{"date": 1}, {"date": 2}],
            "actions": [{"day": 2}],
        }
        edge = feed.edge(f)
        self.assertEqual(edge["nominal"], [{"date": 1}])
        self.assertFalse(edge["actions"])
        self.assertEqual(len(f["actions"]), 1)
        self.assertIsNone(feed.edge(None))

    def test_no_nominal(self):
        with self.assertRaises(ValueError):
            next(feed.cuts(Path("."), first=feed.FIRST))

    @unittest.skipUnless(os.environ.get("R133_DATA"), "С локальными пакетами")
    def test_control(self):
        jobs = list(feed.records(Path(os.environ["R133_DATA"])))
        self.assertEqual(len(jobs), 300)
        self.assertEqual(sum(j["ready"] for j, _, _ in jobs), 235)
        self.assertEqual(jobs[-1][0]["end"], feed.END)


if __name__ == "__main__":
    unittest.main()
