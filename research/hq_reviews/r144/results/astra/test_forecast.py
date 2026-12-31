"""Вымышленные примеры, без обращения к истории"""

import sys
import unittest
from math import exp, inf, nextafter
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r144 import feed
from r144.results.astra.api import _panel, forecast
from r144.results.astra.report import Release, protect_oracle
from r144.results.astra.run import outcomes


def example(h, b, d) -> dict:
    pred = dict(H=h, B=b, mix=(h + b) / 2, fee=0.0)
    choice = {k: feed.choose(v) for k, v in pred.items()}
    return dict(pred=pred, choice=choice, d=d, g=dict(H=1.0, B=exp(d)), ready=True)


class TestForecast(unittest.TestCase):
    def test_lower_mse_worse_action_and_api_units(self):
        # В логарифмических б.п. прогноз H равен 40, смесь дает -1, исход равен 10
        row = example(0.0040, -0.0042, 0.001)
        self.assertEqual((row["choice"]["H"], row["choice"]["mix"]), ("B", "H"))
        result = forecast((row,) * 12)
        expected = dict(mse_H=900e-8, mse_B=2704e-8, mse_mix=121e-8, mse_fee=100e-8,
                        low=-779e-8, high=-779e-8, regret=0.001)
        self.assertEqual(result.keys(), expected.keys())
        for k, v in expected.items():
            self.assertAlmostEqual(result[k], v, places=16)

    def test_tie_cost_is_sharp(self):
        t = feed.EPS
        above = nextafter(t, inf)
        rows = (example(t, t, t), example(above, above, t))
        err, _, loss = _panel(rows)
        self.assertEqual(err["mix"][0], 0)
        self.assertEqual(loss.tolist(), [10000 * t, 0.0])

    def test_both_errors_and_zero_month(self):
        rows = (example(.004, -.0042, .001), example(-.002, .004, -.003),
                dict(example(0, 0, 0), ready=False))
        _, _, loss = _panel(rows)
        scope, counts, changed, gain, wh, wb = outcomes(rows, loss)
        self.assertEqual(scope, dict(months=3, ready=2, mix_B=1, H_B=1, switches=2))
        self.assertEqual(counts, dict(wrong_H=1, wrong_B=1, tied_outcome=1, better=0, worse=2))
        self.assertEqual(changed.tolist(), [True, True, False])
        np.testing.assert_allclose(wh + wb, [10, 30, 0])
        np.testing.assert_allclose(gain, -loss)
        self.assertAlmostEqual(forecast(rows)["regret"], .004 / 3)

    def test_missing_is_not_zero(self):
        with self.assertRaises(ValueError):
            forecast(())
        with self.assertRaises(ValueError):
            forecast((example(0, 0, float("nan")),))

    def test_oracle_complement(self):
        # Даже при большой опоре общей потери вычитание другой оценки может раскрыть четыре месяца
        for changes in (4, 5):
            item: dict = dict(scope=dict(months=270, mix_B=changes),
                        estimates=[dict(measure=k, mean=2.0, status="OK")
                                   for k in ("regret", "slack", "wrong_H", "mae_mix")])
            values = [r["mean"] for r in protect_oracle(item)["estimates"]]
            self.assertEqual(values[:3], [None] * 3 if changes == 4 else [2.0] * 3)
            self.assertEqual(values[3], 2.0)

    def test_protect_residual_and_weighted_months(self):
        report = Release()
        report.add("first", np.ones(8), 2)
        report.add("second", np.array([3.] * 4 + [1.001] * 4), 2)
        self.assertIsNone(report.estimates[-1]["mean"])
        report.add("third", np.array([3.] * 5 + [1.] * 3), 2)
        self.assertIsNotNone(report.estimates[-1]["mean"])
        weighted = np.array([8.] + [0.] * 7)
        report.interval("test", 1, 6, (1., 1.), [weighted, weighted])
        self.assertEqual(report.intervals[0]["low_support"], 1)
        self.assertIsNone(report.intervals[0]["low"])
        self.assertEqual(report.intervals[0]["sign"], "UNKNOWN")


if __name__ == "__main__":
    unittest.main()
