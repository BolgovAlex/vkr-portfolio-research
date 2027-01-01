from dataclasses import replace
from fractions import Fraction
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from api import _gain_bp, _moments, _scan, feed, markowitz
from run import HERE, main


class MarkowitzTests(unittest.TestCase):
    def test_primary_size_and_fixed_turnover_effect(self):
        ctx = feed.example(*feed.PRIMARY)
        control = feed.grouped(feed.control(ctx))
        result, fixed, fixed_score, control_score = _scan(ctx, control)
        self.assertEqual((result["pair"], result["feasible"], fixed), ((160, 0), 25_640, (160, 144)))
        self.assertEqual(fixed_score, control_score)
        self.assertEqual(round(float(_gain_bp(result["score"] - fixed_score, ctx.nav)), 6), 14.956883)

    def test_population_variance_from_direct_deviations(self):
        ctx = feed.example(*feed.PRIMARY)
        pair = (17, 12)
        changes = [wealth - ctx.nav for wealth in feed.wealth(ctx, pair, "H")]
        mean = Fraction(sum(changes), len(changes))
        variance = sum((change - mean) ** 2 for change in changes) / len(changes)
        total, dispersion, score = _moments(ctx, pair)
        self.assertEqual(total, 12 * mean)
        self.assertEqual(dispersion, 144 * variance)
        objective = mean / ctx.nav - Fraction(3, 2) * variance / ctx.nav**2
        self.assertEqual(_gain_bp(score, ctx.nav), 10_000 * objective)

    def test_markup_changes_the_net_mean_without_changing_dispersion(self):
        base = feed.example(80, True, 0, "near")
        marked_up = feed.example(80, True, 100, "near")
        pair = (6, 11)
        self.assertEqual(base.H, marked_up.H)
        self.assertEqual(base.nav, marked_up.nav)
        total, dispersion, score = _moments(base, pair)
        total_new, dispersion_new, score_new = _moments(marked_up, pair)
        extra = (marked_up.debit - base.debit) * sum(pair)
        self.assertGreater(extra, 0)
        self.assertEqual(total_new, total - 12 * extra)
        self.assertEqual(dispersion_new, dispersion)
        self.assertEqual(_gain_bp(score_new - score, base.nav), Fraction(-10_000 * extra, base.nav))

    def test_exact_ties_and_one_value_per_pair(self):
        ctx = replace(feed.example(*feed.PRIMARY), max_count=1)
        with patch.object(feed, "wealth", return_value=(ctx.nav,) * 12) as wealth:
            result, fixed, fixed_score, control_score = _scan(ctx, (1, 0))
        self.assertEqual(result, dict(pair=(0, 0), score=0, total=0, dispersion=0, feasible=3))
        self.assertEqual((fixed, fixed_score, control_score), ((0, 1), 0, 0))
        self.assertEqual([(call.args[1], call.args[2]) for call in wealth.call_args_list],
                         [((0, 0), "H"), ((0, 1), "H"), ((1, 0), "H")])

    def test_empty_is_distinct_from_zero_purchase(self):
        ctx = replace(feed.example(*feed.PRIMARY), max_count=-1)
        self.assertEqual(markowitz(ctx), dict(pair=None, score=None, total=None, dispersion=None, feasible=0))

    def test_cli_will_not_overwrite(self):
        with tempfile.TemporaryDirectory() as parent:
            out = Path(parent) / "existing"
            out.mkdir()
            result = out / "summary.json"
            result.write_text("unchanged", encoding="utf-8")
            with self.assertRaisesRegex(SystemExit, "^STOP - "):
                main([str(HERE.parents[4]), str(out)])
            self.assertEqual(result.read_text(encoding="utf-8"), "unchanged")
