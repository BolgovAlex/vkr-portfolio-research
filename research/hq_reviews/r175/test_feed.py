import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import feed


class Test(unittest.TestCase):
    def test_calendar(self):
        cases = list(feed.cases())
        self.assertEqual(len(set(cases)), 648)
        for k, early, bp in cases:
            seq = list(feed.events(k, early, bp))
            self.assertEqual([m for m, e in seq if e["kind"] == "close"], [1, 2, 3])
            self.assertEqual(len([e for m, e in seq if e["kind"] == "trade"]), 9)
            same = list(feed.events(k, not early, bp))
            self.assertEqual(
                [e for m, e in seq if m == 1], [e for m, e in same if m == 1]
            )
            self.assertEqual(
                [e for m, e in seq if e["kind"] == "trade"],
                [e for m, e in same if e["kind"] == "trade"],
            )

    def test_capacity(self):
        for args, want in zip(feed.PRIMARY, [79, 78, 79, 38], strict=True):
            k, early, _ = args
            s = feed.before_buys(k, early)
            self.assertEqual(min(79, s["cash"] // 100_100_000 - 240), want)
            self.assertEqual(
                s["cash"]
                + sum(s["due"].values())
                + 100 * feed.UNIT * sum(s["qty"].values()),
                100000 * feed.UNIT - s["fees"],
            )

    def test_boundaries(self):
        for k, early, bp in [
            (81, True, 0),
            (-1, True, 0),
            (True, True, 1),
            (30, 1, 0),
            (40, False, 999),
        ]:
            with self.assertRaises(ValueError):
                list(feed.events(k, early, bp))
        self.assertEqual(list(map(len, feed.laws())), [40, 40])


if __name__ == "__main__":
    unittest.main()
