from fractions import Fraction as F
import unittest
from unittest.mock import patch

from api import _cases, evaluate, feed
from disclosure import publishable, support
from run import _iid_minimum, _phases


def forecast(adj, ind):
    return dict(q_adj=adj, q_ind=ind)


class EvaluationTest(unittest.TestCase):
    def test_exact_pinball_values_in_both_directions(self):
        rows = (forecast(F(1, 10), F(1, 5)), forecast(F(1, 4), F(1, 2)))
        actual = (F(3, 10), F(1, 4))
        result = evaluate(rows, actual)
        self.assertEqual(result, dict(
            score_adj=F(19, 200), score_ind=F(43, 800), delta=F(-33, 800),
            over_adj=1, over_ind=1, over_limit=1,
        ))
        self.assertTrue(all(isinstance(result[key], F) for key in ("score_adj", "score_ind", "delta")))

    def test_strict_touch_with_large_exact_denominator(self):
        quarter = F(1, 4)
        one_bit = F(1, 2 ** 300)
        cases = (forecast(quarter, quarter),) * 3
        verdict = evaluate(cases, (quarter - one_bit, quarter, quarter + one_bit))
        self.assertEqual((verdict["over_adj"], verdict["over_ind"], verdict["over_limit"]), (1, 1, 1))
        self.assertEqual(verdict["score_adj"], one_bit / 3)
        limit_touch = _cases(cases[:1], (quarter,))[0]
        self.assertTrue(limit_touch.pass_adj and limit_touch.pass_ind)
        self.assertFalse(limit_touch.over_limit)
        with self.assertRaises(TypeError):
            evaluate(cases[:1], (.25,))

    def test_shift_by_one_month_changes_the_observed_outcome(self):
        months = [1.0] * 60 + [.5] + [1.0] * 12
        days = tuple(f"test-{index}" for index in range(len(months) + 1))

        def events(_root, *, with_close, through):
            self.assertTrue(with_close)
            self.assertEqual(through, days[-2])
            for start, end, value in zip(days[:-1], days[1:], months, strict=True):
                yield "signal", {"job": {"day": start, "end": end}}
                yield "close", dict(day=start, end=end, books={
                    key: dict(multiplier=value, missing_weight=0) for key in feed.BOOKS
                })

        with patch.multiple(feed, N=73, LAST=61, ORIGINS=2):
            with patch.multiple(feed.archive, DAYS=days, events=events):
                panel, outcomes = feed.panel("synthetic", evaluate=True)
        self.assertEqual(tuple(row["t"] for row in panel["H"]), (60, 61))
        self.assertEqual(outcomes["H"], (F(1, 2), F(0)))
        self.assertEqual(evaluate(panel["H"][:1], outcomes["H"][:1])["score_adj"], F(19, 40))
        self.assertEqual(evaluate(panel["H"][:1], outcomes["H"][1:])["score_adj"], F(0))
        with self.assertRaises(ValueError):
            evaluate(panel["H"], outcomes["H"][1:])

    def test_phases_sum_pair_differences_by_calendar_residue(self):
        rows = (forecast(F(1, 5), F(1, 4)),) * 4
        cases = _cases(rows, (F(1, 2), F(0), F(1, 2), F(0)))
        self.assertEqual(_phases((60, 61, 72, 73), cases), dict(negative=1, positive=1, zero=10))

    def test_iid_zero_exceedance_bound(self):
        n = _iid_minimum()
        self.assertEqual(n, 59)
        self.assertGreater(F(19, 20) ** (n - 1), F(1, 20))
        self.assertLessEqual(F(19, 20) ** n, F(1, 20))


class DisclosureTest(unittest.TestCase):
    def test_five_origins_do_not_necessarily_make_five_separate_years(self):
        overlap = tuple(int(i < 5) for i in range(60))
        disjoint = tuple(int(i % 12 == 0) for i in range(60))
        self.assertEqual(support(overlap, 0), 1)
        self.assertEqual(support(disjoint, 0), 5)
        self.assertEqual(support(disjoint, 1), 0)

    def test_blocks_recoverable_overlapping_difference_between_books(self):
        adj = tuple(F(i + 1, 200) for i in range(72))
        ind = tuple(x + F(1, 31) for x in adj)
        altered_adj = tuple(x + F(i < 5, 37) for i, x in enumerate(adj))
        altered_ind = tuple(2 * x + F(1, 29) for x in adj)
        self.assertEqual(publishable({"B": (altered_adj, altered_ind)}), {"B"})
        self.assertEqual(publishable({"H": (adj, ind), "B": (altered_adj, altered_ind)}), {"H"})


if __name__ == "__main__":
    unittest.main()
