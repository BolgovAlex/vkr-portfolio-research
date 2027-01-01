from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r158 import feed
from r158.results.sol_4.api import _price_limit, stress


def example(current, exit_sale, joint, full=None):
    if full is None:
        full = joint
    return dict(c=current, e=exit_sale, t=feed.RATE,
                weights={rule: joint if rule == "joint" else full for rule in feed.RULES})


class StressTests(unittest.TestCase):
    def test_exact_touch_with_fee_on_mandatory_sale(self):
        # Продажа по сниженной цене уменьшает и выручку, и комиссию
        stock = 0.099978002
        row = example((stock,), 0.20, (stock,))
        order = feed.execution(row, "joint")
        self.assertAlmostEqual(order.execution_slope, 0.1998, places=14)
        self.assertAlmostEqual(_price_limit(order), 0.0001, places=14)
        result = stress((row,))
        self.assertEqual(list(result["1"]["failed"].values()), [0] * 5)
        self.assertEqual(list(result["10"]["failed"].values()), [1] * 5)

    def test_epsilon_in_units_of_opening_capital(self):
        stock = 0.099978002
        for extra, failed in ((feed.EPS / 2, 0), (2 * feed.EPS, 1)):
            with self.subTest(extra=extra):
                weight = stock + extra
                row = example((weight,), 0.20, (weight,))
                self.assertEqual(stress((row,))["1"]["failed"]["joint"], failed)

    def test_rescued_lost_and_zero_turnover_pair(self):
        # Полная цель касается общего лимита, экономная имеет запас при 1 б.п.
        rescued = example((0.09,) * 5 + (0.0,) * 5, 0, (0.09,) * 5 + (0.069928,) * 5,
                          (0.079964,) * 10)
        # Экономия оборота сопровождается большей крупнейшей позицией
        lost = example((0.10, 0.05), 0.10, (0.099985, 0.050015), (0.075, 0.075))
        self.assertLess(feed.execution(lost, "joint").turnover,
                        feed.execution(lost, "full").turnover)
        # У полного пакета нарушение, но оборот joint равен нулю
        idle = example((0, 0.09, 0.09), 0, (0, 0.09, 0.09), (0.09997, 0, 0.08003))
        result = stress((rescued, lost, idle))
        self.assertEqual(tuple(result), ("0", "1", "10"))
        self.assertEqual(list(result["0"]["failed"].values()), [0] * 5)
        for rate, expected in (("1", (0, 1, 1, 0)), ("10", (2, 2, 0, 1))):
            counts = result[rate]
            self.assertEqual((counts["failed"]["joint"], counts["failed"]["full"],
                              counts["rescued"], counts["lost"]), expected)


if __name__ == "__main__":
    unittest.main()
