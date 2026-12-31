"""Синтетические проверки, без доступа к производным"""

import sys
import unittest
from math import log
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r154 import feed
from r154.results.astra.api import _evaluate, _panel, _summarize, forecast
from r154.results.astra.disclosure import supported
from r154.results.astra.example import sample
from r154.results.astra.report import section
from r154.results.astra.run import aggregate, certificate, choice, counts_for


def cash() -> dict:
    return dict(ready=False, **feed.decide(feed.envelope((), .5), {}))


class TestForecast(unittest.TestCase):
    def test_full_step_reversal_and_calendar(self):
        row = sample()
        self.assertAlmostEqual(row["budget"], .08)
        a = row["A"]
        # В U противоположные изменения взаимно уничтожаются
        linear = .08 * .001 / a
        exact = log((1 + .08 * .201 / a) * (1 - .08 * .199 / a)) / 2
        self.assertGreater(linear, 0)
        self.assertLess(exact, 0)
        self.assertAlmostEqual(1e4 * exact, -.48069597619, places=8)
        rows = (row,) * 205 + (cash(),) * 65
        got = forecast(rows)
        self.assertEqual(set(got), {"H", "B"})
        for law in feed.LAWS:
            certificate(row, law)
            self.assertEqual(set(got[law]), {"linear", "penalty", "exact", "negative"})
            self.assertEqual(got[law]["negative"], 205)
            self.assertAlmostEqual(got[law]["linear"], linear * 205 / 270)
            self.assertAlmostEqual(got[law]["penalty"], (linear - exact) * 205 / 270)
            self.assertAlmostEqual(got[law]["exact"], exact * 205 / 270)
        self.assertEqual(forecast([row]), forecast([dict(row, actual=object(), net=None, y=None)]))

    def test_preferences_and_epsilon(self):
        row = sample()
        rows = (row, cash())
        panel = _panel(rows)
        counts, votes = counts_for(rows, panel, _summarize(panel))
        self.assertEqual((counts["both_tie"], counts["opposite"], counts["one_tie"]), (1, 1, 0))
        self.assertEqual(counts["H"]["reversal"], 1)
        self.assertEqual(counts["B"]["other_better"], 0)
        self.assertEqual(sum(r["months"] for r in votes), 2)
        self.assertEqual([choice(x * feed.EPS) for x in (-2, -1, 0, 1, 2)],
                         ["H", "tie", "tie", "tie", "B"])

    def test_tied_negative_and_bad_linear_plan(self):
        d = (.03, .02, .06, .02)
        g = (-.4, -.1, -.1, -.05)
        p = feed.allocate(d, .06, g)
        np.testing.assert_allclose(p, (0., .01, .03, .02))
        row: dict = dict(caps=d, budget=.06, p={"H": p}, scores={"H": g})
        certificate(row, "H")
        row["p"]["H"] = (.02, .01, .01, .02)
        with self.assertRaises(ValueError):
            certificate(row, "H")

    def test_no_choice_and_cash_exit(self):
        empty = cash()
        self.assertLess(empty["A"], 1)
        for law in feed.LAWS:
            certificate(empty, law)
            self.assertEqual(_evaluate(empty, law)["U"]["level"], log(empty["A"]))
        paths = {k: np.array([(.2, -.3) * 4]) for k in feed.LAWS}
        for e in (0., 1.):
            row: dict = dict(ready=True, **feed.decide(feed.envelope((0.,) * 8, e), paths))
            for law in feed.LAWS:
                certificate(row, law)
                self.assertEqual(row["p"][law], row["p"]["U"])
                self.assertEqual(_evaluate(row, law)[law]["exact"], 0.)

    def test_domain_and_tiny_loss(self):
        row = sample()
        row["paths"]["H"] = np.array([(-20., 20.) + (0.,) * 6])
        with self.assertRaises(ValueError):
            _evaluate(row, "H")
        row = sample()
        row["paths"]["H"] = np.array([(-20.,) * 8])
        with self.assertRaises(ValueError):
            _evaluate(row, "H")
        self.assertGreater(feed.loss(1e-12), 0)

    def test_suppressed_and_closed_fields(self):
        same, empty = sample(), cash()
        rows = [dict(same if i < 205 else empty, day=d, end=e)
                for i, (d, e) in enumerate(zip(feed.DAYS[:-1], feed.DAYS[1:], strict=True))]
        report = aggregate(rows)
        self.assertEqual(report["status"], "SUPPRESSED")
        self.assertNotIn("estimates", report)
        self.assertIn("скрыты", section(report))
        rows[0]["actual"] = object()
        with self.assertRaises(ValueError):
            aggregate(rows)

    def test_few_sources_by_subtraction(self):
        a = np.arange(30, dtype=float)
        b = a.copy()
        b[:4] += .2
        self.assertFalse(supported(np.column_stack((a, b))))
        self.assertTrue(supported(np.column_stack((a, a ** 2))))


if __name__ == "__main__":
    unittest.main()
