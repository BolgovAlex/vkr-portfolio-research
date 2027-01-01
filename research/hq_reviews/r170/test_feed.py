"""Проверки на искусственном счете без доступа к архиву и решателю"""

from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r170 import feed
from r170.feed import q, ZERO, ONE


def example(shock):
    x = feed.frame((q(".08"), ZERO, ZERO), q(".899994"), (q(".08"), q(".08"), q(".08")))
    paths = {k: ((q(shock), q(".6"), ZERO),) * 40 for k in feed.LAWS}

    def proposed(b, paths):
        w = ["1/2"] * 2 + ["0"] * 38
        return dict(p=["0", "1/50", "0"], theta=["1", "0"], w=[w, ["0"] * 40])

    feed.decide(x, paths, proposed)
    return x


class TestCash(unittest.TestCase):
    def test_alloc(self):
        b = example("-.75")
        self.assertEqual(b["U"], q(".02"))
        self.assertEqual(b["status"], "ALLOC")
        first = feed.partial(b, b["chosen"])
        self.assertEqual(first["cash"], 0)
        self.assertEqual(first["final_cash"], feed.partial(b, b["d"])["final_cash"])

    def test_stop(self):
        b = example("-1")
        self.assertEqual(b["status"], "STOP")
        self.assertIsNone(b["chosen"])
        self.assertGreater(b["witness"]["lower"], feed.BUDGET)

    def test_bounds(self):
        b = example("-.75")
        self.assertRaises(ValueError, feed.partial, b, (0, q(".09"), 0))
        self.assertRaises(
            ValueError,
            feed.lower,
            b,
            {"H": [(0, 0, 0)] * 40, "B": [(0, 0, 0)] * 40},
            (ONE, ZERO),
            ((ONE,) + 39 * (ZERO,), (ZERO,) * 40),
        )

    def test_no_buy(self):
        b = feed.frame((q(".1"),), ZERO, (ZERO,))
        paths = {k: ((ZERO,),) for k in feed.LAWS}
        feed.decide(b, paths, None)
        self.assertEqual((b["P"], b["U"], b["status"]), (0, 0, "PROP"))


if __name__ == "__main__":
    unittest.main()
