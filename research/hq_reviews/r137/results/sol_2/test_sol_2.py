"""Учебный край расчета и публикации"""

import sys
import unittest
from math import fsum, log1p
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r137 import feed
from r137.results.sol_2 import report, study
from r137.results.sol_2.api import Invalid, outcome


class Sol2Tests(unittest.TestCase):
    def test_missing_held_outcome_and_single_charge(self):
        packages = {study.MAIN: {"retain": {"v": (0.03, 0.0), "A": 0.9988}}}
        s = dict(plans=packages)
        known = outcome(s, (0.10, None), *study.MAIN, "retain")
        self.assertAlmostEqual(known["multiplier"], 1.0018)
        self.assertAlmostEqual(known["growth"], log1p(0.0018))
        missing = outcome(s, (None, 0.10), *study.MAIN, "retain")
        self.assertEqual(missing, dict(multiplier=None, growth=None))
        packages[study.MAIN]["retain"]["v"] = (0.0, 0.0)
        self.assertAlmostEqual(outcome(s, (None, None), *study.MAIN, "retain")["multiplier"], 0.9988)

    def test_matched_decomposition_and_maximum_gate(self):
        c, e = (0.08,) * 10, 0.19
        w = (0.09,) * 6 + (0.04,) * 4
        plans = {(name, mode): feed.construct(c, e, w, mode) for name in feed.RULES for mode in feed.MODES}
        s = dict(c=c, e=e, targets=dict.fromkeys(feed.RULES, w), plans=plans, ready=True, end=feed.STRICT_END)
        study.validate(s)
        actual = (-0.20,) * 6 + (0.08,) * 4
        row = study.measure(s, actual)
        whole, mix, size = (row.legs[key] for key in study.LEGS)
        self.assertAlmostEqual(mix["investment"], 0)
        self.assertGreater(size["investment"], 0)
        for key in study.COMPONENTS:
            self.assertAlmostEqual(fsum((mix[key], size[key])), whole[key])
        self.assertAlmostEqual(fsum((whole["cost_saving"], whole["price"])), whole["multiplier"])
        plans[study.MAIN]["retain"] = plans[study.MAIN]["radial"]
        with self.assertRaisesRegex(Invalid, "^MAXIMUM_GAP$"):
            study.validate(s)

    def test_tail_uses_fraction_of_boundary(self):
        values = [i / 100 for i in range(-10, 17)]
        tail = report.tail_weighted([None, *values])
        self.assertAlmostEqual(report.mean(tail), (-0.10 + 0.35 * -0.09) / 1.35)
        self.assertIsNone(tail[0])

    def test_release_cannot_distinguish_a_one_date_residue(self):
        release = report.Release()
        common = [0.002] * 15
        self.assertTrue(release.allow(common))
        self.assertFalse(release.allow([*common[:-1], 0.003]))
        self.assertTrue(release.allow([x * 2 for x in common]))
        late = report.late_row([0.0] * 5 + [None, 0.003])
        self.assertEqual(late, dict(pairs=6, unknown=1, positive=1, negative=0, zero=5, sign="WITHHELD"))

    def test_threshold_uses_sign_and_requires_pair_support(self):
        n = study.COUNTS["STRICT"]
        invest = ("retain/radial", *study.MAIN, "investment")
        growth = (*invest[:3], "growth")
        h = ("robust/control", "history", "delayed", "growth")
        half = ("robust/control", "half", "delayed", "growth")
        values = {invest: [0.01] * n, growth: [0.0001] * n, h: [0.001] * n, half: [0.001] * n}
        lo = {invest: 0.001, growth: -report.DELTA, h: 0.0001, half: 0.0001}
        tested = report.decision(values, lo)
        self.assertEqual(tested["advance"], "REJECT")
        self.assertEqual(tested["growth_superiority"], "REJECT")
        self.assertEqual(tested["ml"], "PASS")
        lo[growth] += 1e-12
        self.assertEqual(report.decision(values, lo)["advance"], "PASS")
        self.assertEqual(report.decision(values, lo)["ml"], "PASS")
        values[growth][-1] = None
        self.assertEqual(report.decision(values, lo)["advance"], "UNKNOWN")
        self.assertEqual(report.decision(values, lo)["ml"], "PASS")


if __name__ == "__main__":
    unittest.main()
