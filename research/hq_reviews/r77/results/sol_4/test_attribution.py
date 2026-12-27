import unittest
import xml.etree.ElementTree as ET
from fractions import Fraction
from itertools import product

from attribution import attribute, price_chart


def row(mark, close, signal_scale, execution_scale, limit, **extra):
    return {
        "regime": "0", "signal": "2020-01-31", "date": "2020-02-03", "security_id": "SYNTHETIC_01",
        "models": "H B", "nominal_mark_cents": mark, "nominal_close_cents": close,
        "signal_scale": signal_scale, "execution_scale": execution_scale,
        "mark_cents": round(mark * Fraction(signal_scale)),
        "close_cents": round(close * Fraction(execution_scale)), "limit_cents": limit, **extra,
    }


class AttributionTests(unittest.TestCase):
    def test_scenario_contribution_includes_interaction(self):
        result = attribute(row(200, 191, "1", "99/100", 190))
        self.assertEqual(result, {
            "nominal_move_bp": "-450", "mode_move_bp": "-191/2", "rounding_bp": "-9/2",
            "conditional_move_bp": "-550", "relative_limit_bp": "-500", "limit_gap_bp": "50",
            "ticks_below_limit": 1, "scale_ratio": "99/100",
            "nominal_below_relative_limit": False, "unrounded_below_relative_limit": True,
        })

    def test_relative_limit_comparison_is_strict(self):
        equality = attribute(row(100, 95, "1", "1", 95))
        self.assertFalse(equality["nominal_below_relative_limit"])
        self.assertFalse(equality["unrounded_below_relative_limit"])
        self.assertEqual((equality["limit_gap_bp"], equality["ticks_below_limit"]), ("0", 0))

    def test_half_even_at_both_dates_and_inconsistent_source(self):
        input_row = row(101, 95, "1/2", "1/2", 49)
        result = attribute(input_row)
        self.assertEqual((input_row["mark_cents"], input_row["close_cents"]), (50, 48))
        self.assertEqual(result["mode_move_bp"], "0")
        self.assertEqual(result["rounding_bp"], "19600/101")
        with self.assertRaises(ValueError):
            attribute({**input_row, "close_cents": 47})

    def test_identities_are_exact_for_both_scenario_directions(self):
        for mark, close, a, b in product((101, 200), (95, 188), ("1/2", "3/2"), ("1/2", "31/20")):
            with self.subTest(mark=mark, close=close, a=a, b=b):
                input_row = row(mark, close, a, b, 49)
                result = attribute(input_row)
                parts = (Fraction(result[key]) for key in ("nominal_move_bp", "mode_move_bp", "rounding_bp"))
                self.assertEqual(sum(parts), Fraction(result["conditional_move_bp"]))
                recorded_mark = input_row["mark_cents"]
                recorded_close = input_row["close_cents"]
                exact_signal, exact_close = mark * Fraction(a), close * Fraction(b)
                close_signal_ratio = exact_close / exact_signal
                residual = (recorded_close - exact_close) - close_signal_ratio * (recorded_mark - exact_signal)
                self.assertEqual(Fraction(result["rounding_bp"]), 10_000 * residual / recorded_mark)
                self.assertEqual(Fraction(result["limit_gap_bp"]),
                                 Fraction(10_000 * (49 - recorded_close), recorded_mark))

    def test_chart_is_parseable_and_deterministic(self):
        left = row(200, 191, "1", "99/100", 190)
        right = row(101, 95, "1/2", "1/2", 49, regime="2", security_id="SYNTHETIC_02 & test")
        rows = [{**item, **attribute(item)} for item in (left, right)]
        svg = price_chart(rows)
        self.assertEqual(svg, price_chart(reversed(rows)))
        root = ET.fromstring(svg)
        ns = {"s": "http://www.w3.org/2000/svg"}
        self.assertEqual(len(root.findall("s:g[@class='price-row']", ns)), 2)
        self.assertIn("SYNTHETIC_02 & test", " ".join(root.itertext()))
        for required in ("Б.П.", "2020-02-03", "ПРИРАЩЕНИЕ РЕЖИМА", "ЦЕНЗУРИРОВАНА"):
            self.assertIn(required, " ".join(root.itertext()).upper())


if __name__ == "__main__":
    unittest.main()
