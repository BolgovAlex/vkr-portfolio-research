from fractions import Fraction as Q
from pathlib import Path
import sys, unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r155 import feed as f


def tape(values):
    for i, x in enumerate(values):
        dates = dict(day=f.archive.DAYS[i], end=f.archive.DAYS[i + 1])
        yield "signal", dict(job=dates)
        yield (
            "close",
            dict(
                **dates,
                books={k: dict(missing_weight=0, multiplier=x) for k in f.BOOKS},
            ),
        )


class TestFeed(unittest.TestCase):
    def test_strict_at_limit(self):
        self.assertEqual(f.summary([2] + [3] * 19, 4), (1, Q(1, 4)))
        self.assertEqual(f.summary([2] * 2 + [3] * 18, 4), (2, Q(1, 2)))
        self.assertEqual(f.summary([5] * 20, 4), (0, Q(-1, 4)))

    def test_49(self):
        for count in (2, 3):
            n, q = f.summary([7] * count + [9] * (49 - count), 10)
            self.assertEqual(n, count)
            self.assertEqual(q > f.LIMIT, count == 3)

    def test_margins(self):
        g = [Q(1)] * 60
        g[0] = Q(1, 2)
        g[-1] = Q(5, 4)
        r = f.origin(tuple(g), 60)
        self.assertEqual((len(r["x"]), len(r["y"])), (49, 49))
        self.assertEqual(r["x"][6:], r["y"][:-6])
        self.assertEqual((r["bad_adj"], r["bad_ind"]), (1, 49))
        self.assertEqual(r["x"][0] * 2, r["unit"])
        self.assertEqual(r["y"][-1] * 4, 5 * r["unit"])

    def test_signal_then_outcome(self):
        with (
            patch.object(f, "LAST", 60),
            patch.object(f, "N", 72),
            patch.object(f, "ORIGINS", 1),
        ):
            prefix = f.frames(tape([1.0] * 60))
            rows, outcomes = f.frames(
                tape([1.0] * 60 + [0.5] + [1.0] * 11), evaluate=True
            )
            self.assertEqual(rows, prefix)
            self.assertEqual(outcomes["H"], (Q(1, 2),))
            self.assertEqual(rows["H"][0]["q_ind"], 0)

    def test_refusal(self):
        for x in (0, -1.0, float("nan")):
            with self.assertRaises(ValueError):
                f.dyadic(x)
        with self.assertRaises(ValueError):
            f.origin((Q(1),) * 59, 60)


if __name__ == "__main__":
    unittest.main()
