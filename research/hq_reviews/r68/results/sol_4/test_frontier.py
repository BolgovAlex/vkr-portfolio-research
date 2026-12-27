import unittest
from fractions import Fraction

from frontier import frontiers


def group(cap, net, date="2020-01-03", side="buy"):
    close = 20_000
    cap = Fraction(cap)
    sign = 1 if side == "buy" else -1
    price = {model: Fraction(slope * 10_000, 10_000 + sign * 3)
             for model, slope in net.items()}
    fee = {model: net[model] - slope for model, slope in price.items()}
    binding_price = close + sign * 2 * cap
    return {
        "cap_bp": cap,
        "slopes_micro": net,
        "price_micro_per_bp": price,
        "fee_micro_per_bp": fee,
        "orders": [{"limit_cents": binding_price}, {"limit_cents": binding_price + sign * 2}],
        "date": date,
        "side": side,
        "close_cents": close,
    }


def witness_rows(result, name, witness):
    return [row for row in result["rows"][name] if row["pair"] == "B-M" and row["witness"] == witness]


class FrontierTests(unittest.TestCase):
    def test_tie_after_saturation_and_strict_crossing(self):
        groups = {
            "2020-01-03/A/buy": group(4, {"B": 2}),
            "2020-02-03/A/sell": group(125, {"B": 1}, "2020-02-03", "sell"),
            "2020-02-03/A/buy": group(2, {"M": 50}, "2020-02-03"),
        }
        result = frontiers(groups, {"B": 100, "H": 85, "M": 80})
        row = result["summary"]["B-M"]
        self.assertEqual(row["frontier_status"], "CROSS")
        self.assertEqual(row["uniform_limit_bp"], 2)
        self.assertEqual(row["uniform_binding_keys"], "2020-02-03/A/buy")
        self.assertEqual(row["touch_bp"], 12)
        self.assertEqual(row["strict_infimum_bp"], 12)
        self.assertIs(row["strict_infimum_attained"], False)
        self.assertEqual(row["first_whole_radius_cross_bp"], 13)
        self.assertEqual(row["gap_at_max_reduction_100_micro"], -88)
        self.assertEqual(row["gap_at_max_advantage_100_micro"], 120)
        self.assertEqual(row["after_package_change_status"], "UNKNOWN")
        self.assertEqual(row["cash_feasibility_status"], "UNKNOWN")

        segments = [entry for entry in result["rows"]["frontier_segments.csv"] if entry["pair"] == "B-M"]
        self.assertEqual([entry["radius_hi_bp"] for entry in segments], [4, 100])
        self.assertEqual([entry["slope_micro_per_bp"] for entry in segments], [3, 1])

        witness, = witness_rows(result, "frontier_witnesses.csv", "TOUCH")
        months = witness_rows(result, "frontier_months.csv", "TOUCH")
        shifts = witness_rows(result, "frontier_keys.csv", "TOUCH")
        self.assertEqual(witness["signed_gap_after_micro"], 0)
        self.assertEqual([entry["adverse_shift_bp"] for entry in shifts], [4, 12])
        self.assertEqual([entry["stress_price_cents"] for entry in shifts], [20_008, 19_976])
        self.assertEqual([entry["reduction_of_initial_advantage_micro"] for entry in months], [8, 12])
        self.assertEqual(sum(entry["fee_difference_micro"] for entry in shifts), witness["fee_difference_micro"])
        self.assertEqual(witness["fee_difference_micro"], Fraction(24, 10_003) - Fraction(36, 9_997))
        strict, = witness_rows(result, "frontier_witnesses.csv", "FIRST_WHOLE_RADIUS_CROSS")
        self.assertEqual(strict["signed_gap_after_micro"], -1)
        maximum, = witness_rows(result, "frontier_witnesses.csv", "MAX_ADVANTAGE_100")
        self.assertEqual(maximum["signed_gap_after_micro"], 120)
        self.assertEqual(maximum["reduction_of_initial_advantage_micro"], -100)
        maximum_key, = witness_rows(result, "frontier_keys.csv", "MAX_ADVANTAGE_100")
        self.assertEqual(maximum_key["key"], "2020-02-03/A/buy")

    def test_endpoint_only_tie(self):
        result = frontiers({"2020-01-03/A/buy": group(125, {"B": 1})}, {"B": 100, "H": 50, "M": 0})
        row = result["summary"]["B-M"]
        self.assertEqual(row["frontier_status"], "TOUCH")
        self.assertEqual(row["touch_bp"], 100)
        self.assertIsNone(row["strict_infimum_bp"])
        self.assertIsNone(row["first_whole_radius_cross_bp"])
        self.assertIsNone(row["first_whole_key_cross_bp"])

    def test_tie_before_end_stays_on_flat_segment(self):
        result = frontiers({"2020-01-03/A/buy": group(5, {"B": 2})}, {"B": 10, "H": 7, "M": 0})
        row = result["summary"]["B-M"]
        self.assertEqual(row["frontier_status"], "TOUCH")
        self.assertEqual(row["touch_bp"], 5)
        self.assertIsNone(row["strict_infimum_bp"])
        self.assertEqual(row["gap_at_max_reduction_100_micro"], 0)

    def test_capacity_bounds_rule_out_a_tie(self):
        result = frontiers({"2020-01-03/A/buy": group(5, {"B": 2})}, {"B": 11, "H": 7, "M": 0})
        row = result["summary"]["B-M"]
        self.assertEqual(row["frontier_status"], "NO")
        self.assertIsNone(row["touch_bp"])
        self.assertEqual(row["minimum_remaining_advantage_100_micro"], 1)
        allowed, = witness_rows(result, "frontier_keys.csv", "MAX_REDUCTION_100")
        self.assertEqual(allowed["adverse_shift_bp"], 5)
        self.assertEqual(allowed["remaining_to_key_limit_bp"], 0)

    def test_strict_whole_radius_and_whole_keys_are_different(self):
        groups = {
            "2020-01-03/A/buy": group(Fraction(3, 2), {"B": 2}),
            "2020-01-03/B/buy": group(125, {"B": 2}),
        }
        result = frontiers(groups, {"B": 16, "H": 11, "M": 10})
        row = result["summary"]["B-M"]
        self.assertEqual(row["touch_bp"], Fraction(3, 2))
        self.assertEqual(row["first_whole_radius_cross_bp"], 2)
        self.assertEqual(row["first_whole_key_cross_bp"], 3)
        split = witness_rows(result, "frontier_keys.csv", "FIRST_WHOLE_RADIUS_CROSS")
        whole = witness_rows(result, "frontier_keys.csv", "FIRST_WHOLE_KEYS_CROSS")
        self.assertEqual([entry["adverse_shift_bp"] for entry in split], [Fraction(3, 2), 2])
        self.assertEqual([entry["adverse_shift_bp"] for entry in whole], [1, 3])

    def test_fractional_cap_can_make_integer_crossing_impossible(self):
        groups = {
            "2020-01-03/A/buy": group(Fraction(3, 2), {"B": 1}),
            "2020-01-03/B/buy": group(Fraction(3, 2), {"B": 1}),
        }
        result = frontiers(groups, {"B": 12, "H": 11, "M": 10})
        row = result["summary"]["B-M"]
        self.assertEqual(row["frontier_status"], "CROSS")
        self.assertEqual(row["first_whole_radius_cross_bp"], 2)
        self.assertIsNone(row["first_whole_key_cross_bp"])

    def test_reversal_from_negative_gap_and_inclusive_sell_limit(self):
        groups = {"2020-01-03/A/sell": group(31, {"M": 1}, side="sell")}
        result = frontiers(groups, {"B": 70, "H": 85, "M": 100})
        row = result["summary"]["B-M"]
        self.assertEqual(row["leading_model"], "M")
        self.assertEqual(row["touch_bp"], 30)
        self.assertEqual(row["first_whole_radius_cross_bp"], 31)
        self.assertEqual(row["gap_at_max_reduction_100_micro"], 1)
        self.assertEqual(row["gap_at_max_advantage_100_micro"], -30)
        key, = witness_rows(result, "frontier_keys.csv", "FIRST_WHOLE_RADIUS_CROSS")
        self.assertEqual(key["stress_price_cents"], key["binding_price_cents"])

    def test_initial_tie_does_not_assign_a_leader(self):
        result = frontiers({"2020-01-03/A/buy": group(5, {"B": 2})}, {"B": 10, "H": 7, "M": 10})
        row = result["summary"]["B-M"]
        self.assertEqual(row["leading_model"], "TIE")
        self.assertEqual(row["frontier_status"], "TOUCH")
        self.assertEqual(row["touch_bp"], 0)
        self.assertIsNone(row["strict_infimum_bp"])
        self.assertIsNone(row["gap_at_max_reduction_100_micro"])
        self.assertIsNone(row["gap_at_max_advantage_100_micro"])
        self.assertEqual(witness_rows(result, "frontier_witnesses.csv", "MAX_ADVANTAGE_100"), [])
        touch, = witness_rows(result, "frontier_witnesses.csv", "TOUCH")
        self.assertEqual(touch["signed_gap_after_micro"], 0)

    def test_order_limit_is_checked_in_witness(self):
        execution = group(5, {"B": 1})
        execution["orders"][0]["limit_cents"] = 20_009
        with self.assertRaisesRegex(ValueError, "лимит заявки"):
            frontiers({"2020-01-03/A/buy": execution}, {"B": 10, "H": 0, "M": 0})


if __name__ == "__main__":
    unittest.main()
