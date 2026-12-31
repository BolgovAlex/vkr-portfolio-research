import sys
import unittest
from pathlib import Path
from unittest.mock import patch
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r135 import feed


def order():
    return dict(
        x=(0.02, 0.1, 0.03, 0.04),
        c=(0.01, 0.1, 0.05, 0.04),
        fee=0.0,
        e=0.0,
        turnover=0.03,
    )


class TestFeed(unittest.TestCase):
    def test_saturated(self):
        o = order()
        m = feed.propose(o, [0, 3, 2, 1])
        self.assertEqual(m, (0, 3, 0.01))
        np.testing.assert_allclose(feed.allocation(o, m), [0.01, 0.1, 0.03, 0.05])

    def test_tie(self):
        o = order()
        self.assertIsNone(feed.propose(o, [1] * 4))
        self.assertIsNone(feed.propose(o, [1, 5, 4, 0]))

    def test_bad_pair(self):
        with self.assertRaises(ValueError):
            feed.allocation(order(), (0, 2, 0.005))
        with self.assertRaises(ValueError):
            feed.allocation(order(), (0, 1, 0.005))
        with self.assertRaises(ValueError):
            feed.propose(order(), [0, 1, np.nan, 2])

    def test_fee(self):
        o = order() | dict(
            fee=0.001, x=(0.02, 0.0998, 0.03, 0.04), c=(0.01, 0.0998, 0.05, 0.04)
        )
        m = feed.propose(o, [0, 3, 2, 1])
        self.assertAlmostEqual(m[2], 0.0001)
        self.assertAlmostEqual(feed.allocation(o, m)[1], 0.0999)

    def test_ranks(self):
        np.testing.assert_allclose(feed.ranks([2, 4, 4, 5]), [-0.375, 0.0, 0.0, 0.375])

    def test_dates(self):
        def synthetic(root, **options):
            for i in range(28):
                job = dict(
                    day=feed.DAYS[i],
                    end=feed.DAYS[i + 1],
                    ready=True,
                    keys=tuple(range(4)),
                    links={j: j for j in range(3)} if i else {},
                    history=[[0.0] * 4] * 36,
                    features=[[0.0, 1.0, 0.0, 2.0]] * 4,
                )
                yield (
                    "signal",
                    dict(job=job, books={"H": order()}, nodes=[[0.0] * 9] * 4),
                )
                yield "close", dict(day=job["day"], actual=(0.0, 0.1, 0.2, -0.3))

        counts = []

        def fixed(s):
            counts.append((len(s["train"]), len(s["link_train"])))
            return {}

        with patch.object(feed.prior, "events", synthetic):
            rows = list(feed.walk(None, fixed))
        self.assertEqual(counts[:3], [(0, 0), (0, 0), (1, 1)])
        self.assertEqual(counts[25], (24, 24))
        self.assertTrue(rows[25]["link_ok"])
        np.testing.assert_array_equal(rows[0]["lost"], [0, 0, 0, 1])
        self.assertIsNone(rows[-1]["lost"])


if __name__ == "__main__":
    unittest.main()
