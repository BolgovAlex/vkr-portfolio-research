import unittest

from api import _measure, _public_gains, feed, quantiles


def active(fact, h=(0, 0), b=(-0.1, -0.1)):
    return {"ready": True, "books": {"M": {"samples": feed.laws(h, b), "y": fact}}}


class QuantileTests(unittest.TestCase):
    def test_paired_score_and_calendar_adjacency(self):
        losing = active(-0.06)
        cash = {"ready": False}
        result = quantiles(iter([losing, losing, cash, losing, losing, losing]))
        self.assertEqual((result["calendar"], result["active"], result["events"]), (6, 5, 5))
        tail, median = (result["quantiles"][level] for level in ("5", "50"))
        self.assertEqual((tail["gain"], median["gain"]), (550.0, 100.0))
        self.assertEqual(tail["H"], {"below": 5, "tied": 0, "adjacent": 3})
        self.assertEqual(tail["MIX"], {"below": 0, "tied": 0, "adjacent": 0})
        self.assertEqual(median["H"], {"below": 5, "tied": 0})

    def test_nearest_rank_and_exact_boundaries_with_repeats(self):
        # Во второй выборке 5% достигаются на второй строке, каждый ноль дает свой голос
        first = (-0.1, 0, 0, *([0.1] * 17))
        second = (*first, 0.1)
        self.assertEqual(_measure(first, -0.1, 5), (False, True, 0))
        self.assertEqual(_measure(second, 0, 5), (False, True, 0))
        self.assertEqual(_measure(second, -1e-12, 5)[:2], (True, False))
        tied = active(-0.05, h=(-0.05, -0.05), b=(-0.05, -0.05))
        result = quantiles([tied])
        self.assertEqual(result["events"], 1)
        self.assertEqual(result["quantiles"]["5"]["MIX"], {"below": 0, "tied": 1, "adjacent": 0})
        self.assertIsNone(result["quantiles"]["5"]["gain"])

    def test_protects_rare_difference_between_two_public_means(self):
        tail = [0.01] * 5
        median = [0.01] * 4 + [0.02]
        self.assertEqual(_public_gains({5: tail, 50: median}), {5: None, 50: None})
        self.assertEqual(_public_gains({5: tail, 50: [0.0] * 5}), {5: 100.0, 50: None})
        self.assertEqual(_public_gains({5: [feed.EPS] * 5, 50: [0.0] * 5}), {5: None, 50: None})
