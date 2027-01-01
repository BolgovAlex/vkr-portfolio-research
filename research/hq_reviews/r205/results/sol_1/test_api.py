"""Авторские проверки достижения расхода и целого порога"""

from itertools import product
from pathlib import Path
import sys
import unittest
from unittest.mock import patch


sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r205 import feed
from r205.results.sol_1 import api


class RiskTest(unittest.TestCase):
    def test_partial_fill_skips_favorable_sale_and_attains_upper_bound(self):
        orders = {
            "BUY": dict(sent=2, m=100, limit=101),
            "SELL": dict(sent=-3, m=200, limit=199),
            "FAVORABLE": dict(sent=-5, m=100, limit=102),
        }
        result = api.risk(dict(start=10_000_000, orders=orders), 120)
        scenario = result["witness"]
        self.assertEqual((result["worst"], result["worst_buy"], result["worst_sell"]), (52_397, 20_606, 31_791))
        self.assertEqual((scenario["BUY"]["q"], scenario["BUY"]["price"]), (2, 101))
        self.assertEqual((scenario["SELL"]["q"], scenario["SELL"]["price"]), (-3, 199))
        self.assertEqual((scenario["FAVORABLE"]["q"], scenario["FAVORABLE"]["price"]), (0, None))

        at_boundary = {name: feed.cost(order, scenario[name]["bound"]) for name, order in orders.items()}
        costs = [
            buy * at_boundary["BUY"] + sell * at_boundary["SELL"] + favorable * at_boundary["FAVORABLE"]
            for buy, sell, favorable in product(range(3), range(4), range(6))
        ]
        self.assertEqual(max(costs), result["worst"])
        self.assertLess(costs[-1], 0)

    def test_exact_package_budget_and_next_cent_jump(self):
        p = dict(start=4_121_200, orders={"BUY": dict(sent=1, m=100, limit=102)})
        equal, over = (api.risk(p, b) for b in (203, 204))
        self.assertEqual((equal["worst"], equal["worst_bp"], equal["meets_25"]), (10_303, "25", True))
        self.assertEqual((over["worst"], over["meets_25"]), (20_306, False))
        self.assertEqual((equal["max_budget"], over["max_budget"]), (203, 203))

    def test_block_at_zero_budget_and_undefined_nav(self):
        orders = {"BUY": dict(sent=1, m=1, limit=1)}
        blocked = api.risk(dict(start=1_000_000, orders=orders), 0)
        self.assertEqual((blocked["worst"], blocked["blocked"], blocked["max_budget"]), (0, 1, 10_000))
        self.assertEqual(blocked["witness"]["BUY"], dict(q=0, price=None, bound=None, cost=0))

        unknown = api.risk(dict(start=0, orders=orders), 3)
        self.assertEqual((unknown["worst"], unknown["status"]), (3, "UNKNOWN"))
        self.assertIsNone(unknown["worst_bp"])
        self.assertIsNone(unknown["meets_25"])
        self.assertIsNone(unknown["max_budget"])

    def test_saved_panel_without_reading_replies(self):
        with (
            patch.object(feed, "replies", side_effect=AssertionError("будущий ответ")),
            patch.object(feed, "cases", side_effect=AssertionError("будущий срез")),
        ):
            result = api.study()
        summary = result["summary"]
        self.assertEqual(summary["orders"], 431)
        self.assertEqual((summary["at_100"]["n"], summary["at_100"]["pass_25"], summary["at_100"]["fail_25"]), (36, 6, 30))
        self.assertEqual(summary["original"]["fail_25"], 36)
        edge = summary["by_book"]["B"]["tightest"]
        self.assertEqual(edge["id"], "B/2020-06-30")
        self.assertEqual((edge["last_ok"]["budget_bp"], edge["last_ok"]["worst"]), (29, 267_217_289))
        self.assertEqual((edge["first_failure"]["budget_bp"], edge["first_failure"]["worst"]), (30, 275_207_682))
        self.assertEqual(result["cases"][edge["id"]]["worst"], 932_659_327)


if __name__ == "__main__":
    unittest.main()
