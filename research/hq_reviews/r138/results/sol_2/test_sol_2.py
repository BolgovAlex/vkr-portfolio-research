"""Учебные проверки счета, порогов и границы публикации"""

import sys
import unittest
from math import fsum, log1p
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r138 import feed
from r138.results.sol_2 import report, study
from r138.results.sol_2.api import outcome


class Sol2Tests(unittest.TestCase):
    def test_full_multiplier_charges_cost_once_and_requires_only_held_price(self):
        simple = dict(v=(0.03, 0.0), A=0.9988, B=0.03, S=0.50)
        s = dict(plans={"robust": {"simple": simple}})
        result = outcome(s, (0.10, None), "robust", "simple")
        self.assertAlmostEqual(result["multiplier"], 1.0018)
        self.assertAlmostEqual(result["growth"], log1p(0.0018))
        self.assertEqual(outcome(s, (None, 0.10), "robust", "simple"), dict(multiplier=None, growth=None))
        simple["v"] = (0.0, 0.0)
        self.assertAlmostEqual(outcome(s, (None, None), "robust", "simple")["multiplier"], 0.9988)

    def test_model_cost_decomposition_and_bound(self):
        c, e = (0.08,) * 10, 0.19
        w = (0.09,) * 6 + (0.04,) * 4
        plans = {name: feed.plans(c, e, w) for name in feed.RULES}
        s = dict(c=c, e=e, targets=dict.fromkeys(feed.RULES, w), plans=plans, ready=True, end=feed.STRICT_END)
        study.validate(s)
        row = study.measure(s, (-0.20,) * 6 + (0.08,) * 4)
        primary = row.comparisons["robust", "simple", "retain"]
        baseline = row.comparisons["robust", "retain", "radial"]
        simple = row.comparisons["robust", "simple", "radial"]
        self.assertAlmostEqual(primary["growth"] + baseline["growth"], simple["growth"])
        self.assertAlmostEqual(fsum(simple[k] for k in ("commission_saved", "shift_saved", "price")),
                               simple["multiplier"])

    def test_fractional_tail_of_multipliers(self):
        losses = [None] + [i / 100 for i in range(-10, 17)]
        weighted, selected = report.tail_weighted(losses)
        self.assertEqual(selected, [0.16, 0.15])
        self.assertIsNone(weighted[0])
        self.assertAlmostEqual(report.mean(weighted), (0.16 + 0.35 * 0.15) / 1.35)
        self.assertEqual(sum(v is not None and v != 0 for v in weighted), 2)

    def test_release_hides_constant_offsets_and_a_small_pair_difference(self):
        levels = [1.0] * 16 + [0.99, 1.03, 1.01, 0.98]
        release = report.Release(20)
        self.assertFalse(release.allow(levels))
        self.assertFalse(release.allow([v - 1 for v in levels]))
        varying = [i / 1000 for i in range(1, 21)]
        self.assertTrue(release.allow(varying))
        self.assertFalse(release.allow([*varying[:-1], 0.15]))
        # Даже если вес крайнего месяца изменился, известный уровень хвоста не раскрывается
        self.assertFalse(release.allow(varying, contributors=[0.1] * 11 + [0.2, 0.4, 0.5]))
        late = report.late_row(report.PRIMARY, [0.0] * 5 + [None, 0.003])
        self.assertEqual(set(late), {"contrast", "target", "metric", "pairs", "unknown", "positive",
                                     "negative", "zero", "sign"})
        self.assertEqual(late["sign"], "WITHHELD")
        n = study.COUNTS["STRICT"]
        baseline = [i / 10_000 for i in range(1, n + 1)]
        nearby = [*baseline[:-1], baseline[-1] + 0.001]
        self.assertFalse(report.prior_safe(report.SIMPLE, {report.SIMPLE: nearby, report.BASELINE: baseline}))
        self.assertFalse(report.prior_safe(report.PRIMARY, {report.PRIMARY: [-x for x in nearby],
                                                           report.BASELINE: baseline}))

    def test_open_equivalence_band_and_retained_effect_above_one(self):
        n = study.COUNTS["STRICT"]
        values = {key: [0.0007] * n for key in (report.PRIMARY, report.SIMPLE, report.BASELINE, *report.MODELS)}
        values[report.BASELINE] = [0.0005] * n
        intervals = {key: (0.0001, 0.0009) for key in values}
        intervals[report.PRIMARY] = (-report.DELTA, report.DELTA - 1e-12)
        self.assertEqual(report.decisions(values, intervals)["equivalence"], "NOT_ESTABLISHED")
        intervals[report.PRIMARY] = (-report.DELTA + 1e-12, report.DELTA - 1e-12)
        self.assertEqual(report.decisions(values, intervals)["equivalence"], "PASS")
        public = {report.SIMPLE: dict(mean_bps=7), report.BASELINE: dict(mean_bps=5)}
        self.assertEqual(report.preserved_share(values, public)["percent"], 140.0)
        public[report.BASELINE]["mean_bps"] = None
        self.assertEqual(report.preserved_share(values, public)["status"], "WITHHELD")
        values[report.PRIMARY][-1] = None
        self.assertEqual(report.decisions(values, intervals)["equivalence"], "UNKNOWN")


if __name__ == "__main__":
    unittest.main()
