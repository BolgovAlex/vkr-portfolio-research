import json
import unittest
from decimal import Decimal, ROUND_HALF_EVEN
from fractions import Fraction
from itertools import product
from math import ceil, floor

from limit_grid import limit_cents, limit_grid


class LimitGridTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = limit_grid()
        cls.rows = cls.result["rows"]["limit_grid.csv"]
        cls.stats = {
            (row["comparison"], row["side"]): row
            for row in cls.result["rows"]["limit_grid_summary.csv"]
        }
        cls.examples = {
            (row["example"], row["side"]): row
            for row in cls.result["rows"]["limit_grid_examples.csv"]
        }

    def test_limit_formulas(self):
        for cents in (1, 19, 20, 21, 200, 203, 1997, 20_000):
            with self.subTest(cents=cents):
                self.assertEqual(limit_cents("BUY", cents), floor(Fraction(105 * cents, 100)))
                self.assertEqual(limit_cents("SELL", cents), ceil(Fraction(95 * cents, 100)))

    def test_grid_is_complete_and_matches_a_direct_limit_check(self):
        scale_pairs = product(("1/2", "4/5", "1", "6/5", "3/2"), repeat=2)
        keys = {
            (side, mark, d, a, b)
            for a, b in scale_pairs
            for side, mark, d in product(
                ("BUY", "SELL"), (200, 203, 1997, 2000, 20_000), range(-5, 6)
            )
        }
        self.assertEqual(len(keys), len(self.rows))
        for row in self.rows:
            side = row["side"]
            mark = row["nominal_signal_cents"]
            price = row["nominal_execution_cents"]
            a = row["signal_scale"]
            b = row["execution_scale"]
            keys.remove((side, mark, price - limit_cents(side, mark), a, b))
            signal_scale = Fraction(a)
            execution_scale = Fraction(b)
            for name, am, bm in (
                ("nominal", Fraction(1), Fraction(1)),
                ("common", signal_scale, signal_scale),
                ("scenario", signal_scale, execution_scale),
            ):
                m = int(
                    (Decimal(mark * am.numerator) / am.denominator).to_integral_value(rounding=ROUND_HALF_EVEN)
                )
                p = int(
                    (Decimal(price * bm.numerator) / bm.denominator).to_integral_value(rounding=ROUND_HALF_EVEN)
                )
                if side == "BUY":
                    accepts = p <= floor(Fraction(105 * m, 100))
                    bound = Fraction(41, 2)
                else:
                    accepts = p >= ceil(Fraction(95 * m, 100))
                    bound = Fraction(39, 2)
                self.assertEqual((row[f"{name}_signal_cents"], row[f"{name}_execution_cents"]), (m, p))
                self.assertEqual(row[f"{name}_accepts"], accepts)
                self.assertEqual(row[f"{name}_margin_twentieths"] >= 0, accepts)
                self.assertLessEqual(abs(Fraction(row["rounding_shift_twentieths"])), bound)
            if a == b:
                self.assertEqual(
                    Fraction(row["continuous_margin_twentieths"]),
                    signal_scale * row["nominal_margin_twentieths"],
                )
        self.assertFalse(keys)

    def test_switch_counts_under_both_reference_definitions(self):
        counts = {
            ("EQUAL_VS_IDENTITY", "BUY"): (275, 3, 3),
            ("EQUAL_VS_IDENTITY", "SELL"): (275, 2, 3),
            ("NONUNIT_EQUAL_VS_IDENTITY", "BUY"): (220, 3, 3),
            ("NONUNIT_EQUAL_VS_IDENTITY", "SELL"): (220, 2, 3),
            ("DIFFERENT_VS_IDENTITY", "BUY"): (1100, 300, 250),
            ("DIFFERENT_VS_IDENTITY", "SELL"): (1100, 300, 250),
            ("DIFFERENT_VS_COMMON_SIGNAL_SCALE", "BUY"): (1100, 304, 254),
            ("DIFFERENT_VS_COMMON_SIGNAL_SCALE", "SELL"): (1100, 300, 246),
        }
        for key, (cases, to_refuse, to_accept) in counts.items():
            with self.subTest(key=key):
                row = self.stats[key]
                self.assertEqual(row["cases"], cases)
                self.assertEqual(row["accept_to_refuse"], to_refuse)
                self.assertEqual(row["refuse_to_accept"], to_accept)
                self.assertEqual(row["switches"], to_refuse + to_accept)

    def test_touch_and_nearest_even_switches(self):
        for side, sample in product(("BUY", "SELL"), ("EQUAL", "CLOSE_SCALES")):
            for suffix, offset, accepts in (("INSIDE", -1, True), ("TOUCH", 0, True), ("OUTSIDE", 1, False)):
                with self.subTest(side=side, sample=sample, suffix=suffix):
                    row = self.examples[(f"{sample}_{suffix}", side)]
                    self.assertEqual(row["scenario_adverse_offset_cents"], offset)
                    self.assertEqual(row["scenario_accepts"], accepts)
        for side, direction, expected in (
            ("BUY", "ACCEPT_TO_REFUSE", (304, 320, 319, False)),
            ("BUY", "REFUSE_TO_ACCEPT", (102, 107, 107, True)),
            ("SELL", "ACCEPT_TO_REFUSE", (102, 96, 97, False)),
            ("SELL", "REFUSE_TO_ACCEPT", (162, 154, 154, True)),
        ):
            with self.subTest(side=side, direction=direction):
                row = self.examples[(f"EQUAL_{direction}", side)]
                self.assertTrue(row["in_grid"])
                self.assertTrue(row["rounding_changes_acceptance"])
                self.assertEqual(
                    (row["scenario_signal_cents"], row["scenario_execution_cents"],
                     row["scenario_limit_cents"], row["scenario_accepts"]),
                    expected,
                )

    def test_cost_is_compared_only_for_two_fills(self):
        example = self.examples[("CLOSE_SCALES_TOUCH", "BUY")]
        self.assertEqual(Fraction(example["nominal_quote_adverse_bp"]), 400)
        self.assertEqual(Fraction(example["scenario_quote_adverse_bp"]), 500)
        self.assertEqual(Fraction(example["vs_nominal_quote_delta_bp"]), 100)
        self.assertEqual(Fraction(example["scenario_fee_usd"]), Fraction("0.0063"))
        self.assertEqual(Fraction(example["vs_nominal_net_cost_delta_usd"]), Fraction("0.20006"))
        self.assertEqual(
            Fraction(example["vs_nominal_net_cost_delta_pct_capital"]), Fraction("0.00020006")
        )
        sell = self.examples[("EQUAL_TOUCH", "SELL")]
        self.assertEqual(Fraction(sell["scenario_cash_change_usd"]), Fraction("9.49715"))
        self.assertEqual(Fraction(sell["scenario_net_cost_usd"]), Fraction("0.50285"))
        for row in self.rows:
            if not row["scenario_accepts"]:
                self.assertIsNone(row["scenario_net_cost_usd"])
                self.assertEqual(Fraction(row["scenario_fee_usd"]), 0)
                self.assertEqual(Fraction(row["scenario_cash_change_usd"]), 0)
            for reference in ("nominal", "common"):
                cost_delta = row[f"vs_{reference}_net_cost_delta_usd"]
                self.assertEqual(cost_delta is not None, row[f"{reference}_accepts"] and row["scenario_accepts"])

    def test_output_is_json_serializable(self):
        self.assertEqual(json.loads(json.dumps(self.result)), self.result)


if __name__ == "__main__":
    unittest.main()
