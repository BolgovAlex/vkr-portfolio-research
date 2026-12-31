import os
import sys
import unittest
from pathlib import Path
import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from r131 import feed


class Checks(unittest.TestCase):
    def test_equal(self):
        c = (0.0,) * 16
        x = feed.equal(16, c, 0.0)
        self.assertAlmostEqual(sum(x), 0.8 / (1 + 0.8 * feed.FEE))
        self.assertEqual(feed.equal(0, (), 0.5), ())
        self.assertEqual(feed.equal(8, (0.1,) * 8, 0.0), (0.1,) * 8)
        self.assertLess(sum(feed.equal(16, c, 0.6)), sum(x))
        with self.assertRaises(ValueError):
            feed.equal(3, (0.1,) * 3, 0)

    def test_rank(self):
        j = {"history": [[0.05, -0.3], [0.05, 0.1], [0.02, -0.1], [0.08, 0.1]]}
        q = feed.historical(j)
        np.testing.assert_array_equal(q[:, 4], [0.05, -0.1])
        a = feed.scenarios(j, q)
        self.assertEqual(a[0, 0], a[1, 0])
        self.assertEqual(a[1, 1], a[3, 1])
        np.testing.assert_array_equal(feed.scenarios(j, q[:, ::-1]), a)
        self.assertLess(a[2, 0], a[0, 0])

    def test_tail(self):
        j = {"history": [[-0.2], [0.0], [0.2], [0.4]]}
        q = np.array([[-1.2] * 3 + [-0.6] * 6])
        self.assertAlmostEqual(feed.scenarios(j, q)[0, 0], -1)
        with self.assertRaises(ValueError):
            feed.scenarios(j, np.full((1, 9), np.nan))
        with self.assertRaises(ValueError):
            feed.historical({"history": [[-1.1]]})

    def test_switch(self):
        k = {"keys": ("A", "B"), "day": "2021-10-29", "end": "2021-11-30"}
        r = {
            "start": k["day"],
            "day": k["end"],
            "rows": {
                "A": {"values": {"snapshot": 0.2, "s02": 0}},
                "B": {"values": {"snapshot": 1, "s02": None}},
            },
        }
        self.assertEqual(feed.actual(k, r), (0, None))
        r["rows"]["A"]["values"]["s02"] = -1.1
        with self.assertRaises(ValueError):
            feed.actual(k, r)
        r["day"] = "2021-12-31"
        with self.assertRaises(ValueError):
            feed.actual(k, r)

    def test_calendar(self):
        self.assertEqual(len(feed.DAYS), 300)
        self.assertEqual(
            (feed.FIRST, feed.LAST, feed.END),
            ("1996-12-31", "2021-11-30", "2021-12-31"),
        )
        self.assertEqual(len(feed.old.dates_for(feed.LAST)), 60)

    @unittest.skipUnless(os.getenv("R131_DATA"), "нужен каталог R131_DATA")
    def test_real(self):
        root = Path(os.environ["R131_DATA"])
        jobs = list(feed.jobs(root))
        self.assertEqual(len(jobs), 300)
        self.assertEqual(sum(r["ready"] for r in jobs), 235)
        self.assertEqual(sum(len(r["keys"]) for r in jobs), 3739)
        self.assertTrue(all(not r["ready"] or max(r["dates"]) < r["day"] for r in jobs))
        self.assertEqual(next(feed.jobs(root, first=feed.LAST)), jobs[-1])
        j, h = next(feed.school(root, through=feed.FIRST))
        self.assertEqual(j, jobs[0])
        self.assertEqual(len(h), j["good"])
        self.assertTrue(all(b["day"] < j["day"] and len(b["y"]) >= 60 for b in h))
        j["dates"][-1] = feed.FIRST
        with self.assertRaises(ValueError):
            feed.check_job(j, feed.FIRST)


if __name__ == "__main__":
    unittest.main()
