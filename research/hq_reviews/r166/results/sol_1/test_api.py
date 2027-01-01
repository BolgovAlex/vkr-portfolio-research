import unittest

from api import _summaries, feed, obstacles

Q = feed.Q


def trial(frozen, *, known=True, e=0):
    m, z, w = ((1,), (Q("0.05"),), (0,)) if known else ((), (), ())
    row = feed.account(m, z, w, e, frozen)
    return dict(row, book="H", plans={feed.PRIMARY: feed.package(row, feed.PRIMARY)})


class ObstacleTests(unittest.TestCase):
    def test_exact_costless_touch_and_cost_only_failure(self):
        row = trial(((Q("0.10"), Q("0.10")),))
        result, extra, _ = _summaries((row,), detail=True)
        self.assertEqual(obstacles((row,)), result)
        limit = result["H"]["LIMIT"]
        self.assertEqual(limit["0"]["passed"], 0)
        self.assertEqual(limit["0"]["impossible"], 0)
        self.assertEqual(extra["H"]["LIMIT"]["0"]["candidate_only"], 1)
        self.assertEqual(limit["100"]["impossible"], 1)
        self.assertEqual(extra["H"]["LIMIT"]["100"]["impossible_frozen"], 1)
        self.assertEqual(extra["H"]["LIMIT"]["100"]["impossible_stocks"], 0)

    def test_one_zero_target_differs_from_two_failed_targets(self):
        one = trial(((Q("0.05"), 0), (Q("0.07"), Q("0.1"))))
        two = trial(((Q("0.05"), 0), (Q("0.07"), 0)))
        result, _, relaxation = _summaries((one, two), detail=True)
        self.assertEqual(result["H"]["TARGET"]["100"]["impossible"], 2)
        self.assertEqual(result["H"]["LIMIT"]["100"]["actions"], 2)
        self.assertEqual(relaxation["H"]["100"], {
            "limit_only": 2, "actions": 2, "buys": 0, "one": 1,
            "one_action": 1, "one_buy": 0, "zero_target": 2, "one_zero_target": 1,
        })

    def test_aggregate_stock_cap_without_single_issue(self):
        row = trial(((Q("0.08"), 0),) * 10, known=False)
        result, extra, _ = _summaries((row,), detail=True)
        self.assertEqual(result["H"]["LIMIT"]["0"]["passed"], 1)
        self.assertEqual(result["H"]["LIMIT"]["100"]["frozen"], 0)
        self.assertEqual(result["H"]["LIMIT"]["100"]["stocks"], 1)
        self.assertEqual(extra["H"]["LIMIT"]["100"]["impossible_stocks"], 1)
        self.assertEqual(extra["H"]["LIMIT"]["100"]["impossible_frozen"], 0)

    def test_confirmed_exit_alone_is_not_an_action(self):
        row = trial(((Q("0.05"), Q("0.08")),), known=False, e=Q("0.10"))
        result = obstacles((row,))
        self.assertEqual(result["H"]["TARGET"]["100"]["passed"], 1)
        self.assertEqual(result["H"]["TARGET"]["100"]["actions"], 0)
        self.assertEqual(result["H"]["TARGET"]["100"]["buys"], 0)
        self.assertTrue(all(v == 0 for v in result["M"]["LIMIT"]["100"].values()))
