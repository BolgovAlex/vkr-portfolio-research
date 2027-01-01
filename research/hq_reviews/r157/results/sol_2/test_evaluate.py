from fractions import Fraction as F
import unittest

from api import COUNTERS, evaluate, feed
from run import summarize


def position(t=60, r=F(1), s=F(1), d=F(2, 3)):
    return dict(t=t, z_r=r, z_s=s, z_d=d)


def recovery(final=F(5, 4)):
    path = [F(1)] * 13
    path[5], path[6] = F(3, 2), F(6, 5)
    path[-1] = final
    return tuple(path)


def direct_events(path, z):
    """Независимая сверка по капиталу и всем допустимым парам индексов"""
    cash = [1 + z * (g - 1) for g in path]
    return (
        cash[-1] < F(3, 4),
        min(cash) < F(3, 4),
        any(q < F(3, 4) * p for j, q in enumerate(cash) for p in cash[:j]),
    )


class EvaluationTest(unittest.TestCase):
    def test_remembers_peak_across_halves_despite_recovery(self):
        path = recovery()
        self.assertEqual(direct_events(path, F(1)), (False, False, True))
        self.assertFalse(direct_events(path[:7], F(1))[-1])
        self.assertFalse(direct_events(path[6:], F(1))[-1])
        self.assertEqual(evaluate((position(),), (path,)), dict(
            end_r=0, start_r=0, dd_r=1, dd_s=1, dd_d=0, prevented=1, fewer_end=1,
            disjoint=1, better=0, worse=1, equal=0,
        ))

    def test_strict_touch_of_peak_threshold_with_large_denominator(self):
        path = recovery()
        boundary = F(2, 3)
        tiny = F(1, 2 ** 300)
        exact = evaluate((position(d=boundary),), (path,))
        over = evaluate((position(d=boundary + tiny),), (path,))
        self.assertEqual((exact["dd_d"], over["dd_d"]), (0, 1))
        self.assertEqual((exact["prevented"], over["prevented"]), (1, 0))

    def test_includes_initial_peak_and_exact_terminal_boundary(self):
        bottom = F(3, 4)
        limit = (F(1),) + (bottom,) * 12
        lower = (F(1), bottom - F(1, 2 ** 300)) + (bottom,) * 11
        flat_risk = position(d=F(1))
        exact = evaluate((flat_risk,), (limit,))
        dip = evaluate((flat_risk,), (lower,))
        self.assertEqual(tuple(exact[k] for k in ("end_r", "start_r", "dd_r")), (0, 0, 0))
        self.assertEqual(tuple(dip[k] for k in ("end_r", "start_r", "dd_r")), (0, 1, 1))

    def test_allocation_can_improve_or_leave_end_capital_equal(self):
        rows = (position(60, d=F(0)), position(61))
        observed = ((F(1),) + (F(2, 3),) * 12, recovery(F(1)))
        result = evaluate(rows, observed)
        self.assertEqual((result["better"], result["worse"], result["equal"]), (1, 0, 1))
        self.assertEqual((result["prevented"], result["fewer_end"], result["disjoint"]), (2, 0, 1))

    def test_packs_years_without_shared_months(self):
        rows = tuple(position(t) for t in (60, 61, 71, 72, 83, 84))
        result = evaluate(rows, (recovery(),) * len(rows))
        self.assertEqual((result["prevented"], result["disjoint"]), (6, 3))

    def test_missing_month_and_nonexact_inputs_are_refused(self):
        rows = (position(),)
        for actual in ((), (recovery()[:-1],), ((1.0,) + recovery()[1:],)):
            with self.assertRaises(ValueError):
                evaluate(rows, actual)


class PublicationTest(unittest.TestCase):
    def test_summary_has_only_the_approved_counters_per_book(self):
        rows = tuple(position(t) for t in range(60, 60 + feed.ORIGINS))
        panel = dict.fromkeys(feed.BOOKS, rows)
        observed = dict.fromkeys(feed.BOOKS, (recovery(),) * feed.ORIGINS)
        output = summarize(panel, observed)
        self.assertEqual(set(output), {"status", "books"})
        for result in output["books"].values():
            self.assertEqual(set(result), set(COUNTERS))
            self.assertTrue(all(type(value) is int for value in result.values()))
            self.assertEqual(result["prevented"], feed.ORIGINS)
            self.assertEqual(result["disjoint"], 17)


if __name__ == "__main__":
    unittest.main()
