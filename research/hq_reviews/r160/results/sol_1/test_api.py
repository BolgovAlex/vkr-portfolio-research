from dataclasses import replace
from fractions import Fraction
import unittest

from api import _credited_orders, _result, _with_proceeds, _within, feed, markowitz


def book(name, cash, qty, h, b, pending=0):
    return feed.Book(name, (100,) * feed.N, qty, cash, pending, 0, tuple(h), tuple(b))


class MarkowitzTests(unittest.TestCase):
    def test_exact_choice_and_moments_against_fraction_score(self):
        h = tuple((risk, 100, *(0,) * 7) for risk in (-5000, 5500) * 6)
        b = ((200, -100, *(0,) * 7),) * 12
        s = book("moments", 11 * feed.USD, feed.ZERO, h, b)
        m = markowitz(s)

        def rank(p):
            x = [Fraction(w - s.nav, s.nav) for w in feed.wealth(s, p, "H")]
            mean = sum(x) / 12
            var = sum((r - mean) ** 2 for r in x) / 12
            return -(mean - Fraction(3, 2) * var), p.turn, p.q

        expected = min(feed.feasible(s), key=rank)
        self.assertEqual(m["q"], (0, 1, *(0,) * 7))
        self.assertEqual(m["q"], expected.q)
        self.assertEqual(m["variance"], 0)
        self.assertAlmostEqual(m["mean_bp"], 79.99 / 11)
        self.assertAlmostEqual(m["score_bp"], -10_000 * rank(expected)[0])

    def test_clean_current_sales_expand_set_without_spending_pending(self):
        old = (1, *(0,) * 8)
        mu = ((-1000, 400, *(0,) * 7),) * 12
        s = book("funding", feed.CENT, old, mu, mu, pending=949 * feed.CENT)
        m = markowitz(s)
        credited = _result(s, *_with_proceeds(s))
        self.assertEqual((m["status"], m["feasible"], m["q"]), ("PLAN", 2, feed.ZERO))
        self.assertEqual((credited["feasible"], credited["q"]), (10, (0, 1, *(0,) * 7)))
        original = feed.order(s, credited["q"])
        enlarged = next(p for p in _credited_orders(s) if p.q == credited["q"])
        self.assertFalse(original.ok)
        self.assertTrue(enlarged.ok)
        self.assertEqual(enlarged.free, 6_000_000)
        self.assertEqual(enlarged.nav, original.nav)

    def test_post_fee_limit_at_initial_ten_percent(self):
        s = next(s for s in feed.cases() if s.name == "edge")
        q = (2, *s.qty[1:])
        p = feed.order(s, q)
        self.assertGreaterEqual(p.free, 0)
        self.assertEqual(10 * p.largest, s.nav)
        self.assertEqual(s.nav - p.nav, 999_500_000)
        self.assertGreater(10 * p.largest, p.nav)
        self.assertFalse(p.ok)
        self.assertFalse(replace(p, free=p.free + p.credit).ok)

    def test_equal_criterion_breaks_tie_by_quantity(self):
        s = book("tie", 101 * feed.CENT, feed.ZERO, ((100, 100, *(0,) * 7),) * 12,
                 ((100, 100, *(0,) * 7),) * 12, pending=949 * feed.CENT)
        self.assertEqual(markowitz(s)["q"], (0, 1, *(0,) * 7))

    def test_exact_threshold_and_search_stop(self):
        unit = 10 ** 300
        self.assertTrue(_within(201 * unit, 200 * unit))
        self.assertFalse(_within(201 * unit + 1, 200 * unit))
        large = replace(next(iter(feed.cases())), cash=1_000_000 * feed.USD)
        with self.assertRaisesRegex(ValueError, "STOP размер перебора"):
            markowitz(large)
