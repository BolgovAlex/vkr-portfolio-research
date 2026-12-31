from pathlib import Path
import sys, unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r143 import feed


class TestTransfers(unittest.TestCase):
    def make(self, x, h, c):
        fee = feed.FEE * sum(feed.sides(c, 0.0, x))
        return feed.decide(x, h, c, 0.0, fee)

    def test_equalized_amount(self):
        goals, groups = self.make(
            (0.07, 0.03, 0.04, 0.06), (0.03, 0.07, 0.07, 0.03), (0.01, 0.01, 0.08, 0.08)
        )
        self.assertAlmostEqual(groups["buy"]["moved"], 0.02)
        self.assertAlmostEqual(groups["sell"]["moved"], 0.01)
        self.assertAlmostEqual(goals["full"][2], 0.07)
        self.assertAlmostEqual(goals["hist"][2], 0.05)
        for v in goals.values():
            self.assertAlmostEqual(sum(v), 0.20)

    def test_membership(self):
        goals, groups = self.make(
            (0.07, 0.03, 0.0), (0.000001, 0.07, 0.05), (0.01, 0.01, 0.0)
        )
        self.assertGreater(groups["buy"]["moved"], 0)
        self.assertEqual(groups["dust_buy"]["moved"], 0)
        self.assertEqual(goals["dust_hist"], goals["base"])
        self.assertEqual(goals["hist"][2], 0.0)

    def test_before_close(self):
        d, e = feed.DAYS[:2]
        order = dict(x=(), c=(), e=0.2, fee=0.2 * feed.FEE)
        events = []

        def tape(*a, **k):
            yield (
                "signal",
                dict(
                    job=dict(day=d, end=e, ready=False), books={"H": order, "B": order}
                ),
            )
            events.append("close")
            yield (
                "close",
                dict(
                    day=d,
                    end=e,
                    actual=(),
                    books={"B": dict(multiplier=1 - order["fee"])},
                ),
            )

        original = feed.decide

        def plan(*a):
            events.append("decide")
            return original(*a)

        with (
            patch.object(feed.previous, "events", tape),
            patch.object(feed, "decide", plan),
        ):
            value = next(feed.walk(None))
        self.assertEqual(events, ["decide", "close"])
        self.assertAlmostEqual(value["g"]["hist"], 1 - 0.2 * feed.FEE)


if __name__ == "__main__":
    unittest.main()
