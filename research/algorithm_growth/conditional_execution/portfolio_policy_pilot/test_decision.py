from decimal import Decimal
import json
import unittest

import numpy as np

from research.algorithm_growth.conditional_execution.portfolio_policy_pilot.decision import evaluate


class PortfolioPolicyTest(unittest.TestCase):
    def test_scales_purchases_and_reserves_settled_cash(self):
        returns = np.tile([0.0, 0.2], (100, 1))
        returns[:2, 1] = -0.5
        inputs = (returns, ["A", "B"], {"A": 20}, {"A": "10", "B": "10"},
                  [("A", -20, "10"), ("B", 37, "10")], Decimal("1000"), "180.18", "10")

        result = evaluate(*inputs, True)
        chosen = result["selected"]
        assert result["status"] == "selected"
        assert chosen["buy_fraction"] == 0.5
        assert chosen["orders"] == [["A", -20, "10"], ["B", 18, "10"]]
        assert chosen["cash"]["required_for_purchases"] == "180.18"
        assert chosen["cash"]["settled_cash_less_purchase_reserve"] == "0"
        self.assertAlmostEqual(chosen["risk"]["max_loss_fraction"], 0.09 / (1 - 0.00038))
        assert chosen["risk"]["exceedance_paths"] == 0
        assert chosen["nominal_score"] > 0
        assert chosen["robust_score"] == 0
        assert chosen["masks"]["no_sales"]["fill_mask"] == [False, True]
        large = result["candidates"][3]
        assert not large["cash"]["passes"]
        assert large["risk"]["exceedance_paths"] == 2
        json.dumps(result, allow_nan=False)

        unchanged = evaluate(*inputs, False)
        assert unchanged["status"] == "unchanged_no_known_unsold_excess"
        assert unchanged["selected"]["orders"][-1] == ["B", 37, "10"]
        assert not unchanged["selected"]["admissible"]


    def test_positive_nominal_growth_does_not_override_negative_mask(self):
        returns = np.tile([[-0.4, -0.1], [0.8, 0.12]], (50, 1))
        result = evaluate(
            returns, ["A", "B"], {"A": 20}, {"A": "10", "B": "10"},
            [("A", -20, "10"), ("B", 4, "10")], "1000", "800", 0, True,
        )
        original = result["candidates"][4]
        assert original["risk"]["passes"]
        assert original["nominal_score"] > 0
        assert original["masks"]["no_sales"]["expected_log_delta"] < 0
        assert not original["growth_passes"]
        assert result["selected"]["action"] == "sell_only"


    def test_hold_then_explicit_failure_at_conservative_threshold(self):
        result = evaluate(
            np.tile([-0.7, 0.3], (100, 1)), ["A", "B"], {"A": 20, "B": 20},
            {"A": 10, "B": 10}, [("B", -20, 10)], "1000", "600", 0, True,
        )
        assert result["candidates"][0]["risk"]["exceedance_paths"] == 100
        assert result["selected"]["label"] == "hold"

        returns = np.zeros((100, 1))
        returns[0, 0] = -0.5
        returns[1, 0] = -1
        result = evaluate(returns, ["A"], {"A": 20}, {"A": 10}, [], "1000", "800", 0, True)
        assert result["status"] == "no_admissible_action"
        assert result["selected"] is None
        risk = result["candidates"][-1]["risk"]
        assert risk["allowed_exceedance_paths"] == 1
        assert risk["definite_exceedance_paths"] == 1
        assert risk["uncertain_paths"] == 1
        assert risk["exceedance_paths"] == 2


    def test_favorable_limit_improves_post_transition_nav(self):
        result = evaluate(
            np.full((100, 1), -0.2), ["A"], {}, {"A": 10},
            [("A", 50, 8)], "1000", "1000", 0, True,
        )
        original = result["candidates"][4]
        self.assertAlmostEqual(original["risk"]["max_loss_fraction"], 0.1 / 1.1)
        self.assertAlmostEqual(original["nominal_score"], 0)

    def test_partial_execution_can_breach_when_every_systematic_mask_passes(self):
        result = evaluate(
            np.tile([-0.7, 0.8], (100, 1)), ["A", "B"], {}, {"A": 10, "B": 10},
            [("A", 20, 10), ("B", 20, 10)], "1000", "1000", 0, True,
        )
        original = result["candidates"][4]
        assert all(mask["max_loss_fraction"] <= 0.1 for mask in original["masks"].values())
        self.assertAlmostEqual(original["risk"]["max_loss_fraction"], 0.14)
        assert original["risk"]["exceedance_paths"] == 100
        assert not original["admissible"]
        assert result["selected"]["label"] == "buy_50_pct"
