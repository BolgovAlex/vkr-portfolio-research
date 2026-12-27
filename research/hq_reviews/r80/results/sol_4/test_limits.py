import unittest
from fractions import Fraction

from limits import SHIFTS_BP, side_case


class LimitCaseTests(unittest.TestCase):
    def test_buy_floors_limit_ceilings_scenario_and_keeps_exact_witnesses(self):
        case = side_case(301, 315, "buy")
        self.assertEqual(case["limit_cents"], 316)
        self.assertEqual(case["base_status"], "PASS")
        self.assertEqual(case["signal_move_bp"], Fraction(140_000, 301))
        self.assertEqual(case["headroom_bp"], Fraction(2_000, 63))
        self.assertEqual(case["quote_step_bp"], Fraction(2_000, 63))
        self.assertEqual(case["touch_bp"], Fraction(2_000, 63))
        self.assertEqual(case["first_integer_refusal_bp"], 32)
        self.assertEqual(case["next_adverse_tick_bp"], Fraction(4_000, 63))
        touch = case["touch"]
        next_tick = case["next_adverse_tick"]
        assert touch is not None and next_tick is not None
        self.assertEqual((touch["price_cents"], touch["status"]), (316, "PASS"))
        self.assertEqual((next_tick["price_cents"], next_tick["status"]), (317, "NEW_REFUSAL"))
        self.assertEqual([case["grid"][shift]["price_cents"] for shift in SHIFTS_BP], [315, 316, 316, 319])
        self.assertEqual(case["first_grid_refusal_bp"], 100)

    def test_sell_ceilings_limit_floors_scenario_and_keeps_exact_witnesses(self):
        case = side_case(301, 287, "sell")
        self.assertEqual(case["limit_cents"], 286)
        self.assertEqual(case["base_status"], "PASS")
        self.assertEqual(case["signal_move_bp"], Fraction(-140_000, 301))
        self.assertEqual(case["headroom_bp"], Fraction(10_000, 287))
        self.assertEqual(case["touch_bp"], Fraction(10_000, 287))
        self.assertEqual(case["first_integer_refusal_bp"], 35)
        self.assertEqual(case["next_adverse_tick_bp"], Fraction(20_000, 287))
        touch = case["touch"]
        next_tick = case["next_adverse_tick"]
        assert touch is not None and next_tick is not None
        self.assertEqual((touch["price_cents"], touch["status"]), (286, "PASS"))
        self.assertEqual((next_tick["price_cents"], next_tick["status"]), (285, "NEW_REFUSAL"))
        self.assertEqual([case["grid"][shift]["price_cents"] for shift in SHIFTS_BP], [287, 286, 286, 284])
        self.assertEqual(case["first_grid_refusal_bp"], 100)

    def test_equality_passes_and_a_positive_shift_moves_past_the_limit(self):
        for side, close in (("buy", 105), ("sell", 95)):
            with self.subTest(side=side):
                case = side_case(100, close, side)
                self.assertEqual(case["touch_bp"], 0)
                self.assertEqual(case["grid"][0]["status"], "PASS")
                self.assertEqual(case["grid"][1]["status"], "NEW_REFUSAL")
                self.assertEqual(case["first_integer_refusal_bp"], 1)
                self.assertEqual(case["first_grid_refusal_bp"], 1)

    def test_exact_integer_touch_and_no_failure_on_the_grid(self):
        for side in ("buy", "sell"):
            with self.subTest(side=side):
                case = side_case(1000, 1000, side)
                self.assertEqual(case["headroom_bp"], 500)
                self.assertEqual(case["touch_bp"], 500)
                self.assertEqual(case["first_integer_refusal_bp"], 501)
                self.assertIsNone(case["first_grid_refusal_bp"])
                self.assertTrue(all(row["status"] == "PASS" for row in case["grid"].values()))

    def test_initial_refusals_do_not_become_new_refusals(self):
        for side, close in (("buy", 106), ("sell", 94)):
            with self.subTest(side=side):
                case = side_case(100, close, side)
                self.assertEqual(case["base_status"], "INITIAL_REFUSAL")
                self.assertEqual(case["headroom_bp"], Fraction(-10_000, close))
                self.assertIsNone(case["touch_bp"])
                self.assertIsNone(case["first_grid_refusal_bp"])
                self.assertTrue(all(row["status"] == "INITIAL_REFUSAL" for row in case["grid"].values()))

    def test_missing_prices_leave_the_available_input_and_keep_status_unknown(self):
        case = side_case(None, 100, "buy")
        self.assertIsNone(case["limit_cents"])
        self.assertIsNone(case["headroom_bp"])
        self.assertEqual(case["quote_step_bp"], 100)
        self.assertEqual(case["grid"][100]["price_cents"], 101)
        self.assertEqual(case["grid"][100]["status"], "UNKNOWN")
        self.assertEqual(case["grid"][100]["reason"], "MISSING_MARK")
        case = side_case(100, None, "sell")
        self.assertEqual(case["limit_cents"], 95)
        self.assertIsNone(case["grid"][0]["price_cents"])
        self.assertEqual(case["grid"][0]["status"], "UNKNOWN")
        self.assertEqual(case["grid"][0]["reason"], "MISSING_CLOSE")
        self.assertEqual(side_case(None, None, "sell")["grid"][10]["reason"], "MISSING_MARK_AND_CLOSE")

    def test_zero_neighbor_is_inadmissible_without_indicating_missing_source(self):
        case = side_case(1, 1, "sell")
        neighbor = case["next_adverse_tick"]
        assert neighbor is not None
        self.assertEqual(case["base_status"], "PASS")
        self.assertEqual(case["next_adverse_tick_bp"], 10_000)
        self.assertEqual(neighbor["raw_rounded_cents"], 0)
        self.assertIsNone(neighbor["price_cents"])
        self.assertEqual(neighbor["reason"], "NONPOSITIVE_SCENARIO_PRICE")
        self.assertEqual(neighbor["status"], "NEW_REFUSAL")
        self.assertEqual(case["grid"][1], neighbor)

    def test_bad_arguments_are_distinct_from_unknown_prices(self):
        for mark, close, side in ((0, 100, "buy"), (100, -1, "sell"), (True, 99, "buy"), (100, 100, "x")):
            with self.subTest(mark=mark, close=close, side=side):
                with self.assertRaises(ValueError):
                    side_case(mark, close, side)


if __name__ == "__main__":
    unittest.main()
