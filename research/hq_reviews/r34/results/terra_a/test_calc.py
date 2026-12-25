"""Изолированные проверки R34 без новых сделок и годового пути"""

import importlib.util
import unittest
from fractions import Fraction
from pathlib import Path


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load {name}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


HERE = Path(__file__).resolve().parent
calc = load("r34_calc", HERE / "calc.py")
depth = load("r33_depth", HERE.parents[2] / "r33/results/terra_a/depth.py")


def exit_row(**changes):
    return {"model": "H", "signal": "2020-02-28", "security_id": "TEST.ID",
            "symbol": "TEST", "shares": "10", "mark_usd": "100.00",
            "authorization": "NOT_GRANTED", **changes}


def price_row(**changes):
    return {"signal": "2020-02-28", "date": "2020-03-02", "security_id": "TEST.ID",
            "source_rows": "1", "source_status": "conditional_nominal_vendor_close",
            "source_close_usd": "100", "share_factor_from_anchor": "1.0",
            "cash_failure": "false", "basis_failure": "false", "unit": "USD",
            "unit_evidence": "nominal_close_candidate_usd", "admissible": "OK",
            "admissible_close_usd": "100", "reason": "", **changes}


class FrozenTests(unittest.TestCase):
    def test_limit_rounds_up_in_cents_and_preserves_input(self):
        rows = [exit_row(mark_usd="111.67"),
                exit_row(model="B", mark_usd="1.001", shares="1")]
        frozen = calc.freeze_limits(rows)
        self.assertEqual([row["sell_limit_cents"] for row in frozen], [10609, 96])
        self.assertEqual(frozen[0]["mark_usd"], "111.67")
        self.assertEqual(frozen[1]["shares"], 1)
        self.assertEqual(list(frozen[0]), list(calc.FROZEN_FIELDS))
        self.assertEqual(rows[1]["shares"], "1")

    def test_only_the_mark_changes_the_limit(self):
        row = exit_row(source_close_usd="10000", admissible_close_usd="0.01")
        other = exit_row(source_close_usd="0.01", admissible_close_usd="10000")
        self.assertEqual(calc.freeze_limits([row]), calc.freeze_limits([other]))
        self.assertEqual(calc.freeze_limits([row])[0]["sell_limit_cents"], 9500)

    def test_rejects_bad_inputs_and_duplicate_identity(self):
        bad = [exit_row(shares="0"), exit_row(shares="1.5"), exit_row(shares=True),
               exit_row(mark_usd=1.1), exit_row(mark_usd="0"), exit_row(model=""),
               exit_row(security_id=""), exit_row(symbol=""), exit_row(signal="2020-03-02"),
               exit_row(authorization="GRANTED")]
        for row in bad:
            with self.subTest(row=row), self.assertRaises(ValueError):
                calc.freeze_limits([row])
        with self.assertRaises(ValueError):
            calc.freeze_limits([exit_row(), exit_row(symbol="OTHER")])
        with self.assertRaises(ValueError):
            calc.freeze_limits([exit_row(), exit_row(model="B", symbol="OTHER")])

    def test_rejects_tampered_frozen_limit(self):
        frozen = calc.freeze_limits([exit_row()])
        frozen[0]["sell_limit_cents"] += 1
        with self.assertRaises(ValueError):
            calc.scenarios(frozen, {"TEST.ID": price_row()}, depth)


class ScenarioTests(unittest.TestCase):
    def test_three_points_exact_touch_and_first_below(self):
        frozen = calc.freeze_limits([exit_row(shares="10", mark_usd=Fraction(9990, 95))])
        result = calc.scenarios(frozen, {"TEST.ID": price_row()}, depth)
        self.assertEqual([r["scenario"] for r in result], list(calc.SCENARIOS))
        self.assertEqual([r["decline_bps"] for r in result], [0, 10, 11])
        self.assertEqual([r["scenario_price_usd"] for r in result],
                         [Fraction(100), Fraction(999, 10), Fraction(9989, 100)])
        self.assertEqual([r["limit_relation"] for r in result], ["ABOVE", "EQUAL", "BELOW"])
        self.assertEqual(result[1]["required_first_shares"], 0)
        self.assertEqual(result[1]["same_price_full_depth_requirement"], 10)
        self.assertEqual(result[2]["required_first_shares"], "UNKNOWN")
        for row in result:
            self.assertEqual(list(row), list(calc.SCENARIO_FIELDS))
            self.assertEqual((row["observed_depth"], row["actual_execution"],
                              row["actual_slippage"], row["scope"], row["authorization"]),
                             ("UNKNOWN", "UNKNOWN", "UNKNOWN", "TEST_ONLY", "NOT_GRANTED"))

    def test_books_are_separate_and_last_drop_is_inclusive(self):
        frozen = calc.freeze_limits([exit_row(shares="10"), exit_row(model="B", shares="1")])
        rows = calc.scenarios(frozen, {"TEST.ID": price_row()}, depth)
        self.assertEqual(len(rows), 6)
        self.assertEqual([row["model"] for row in rows], ["H"] * 3 + ["B"] * 3)
        self.assertEqual(rows[0]["shares"], 10)
        self.assertEqual(rows[3]["shares"], 1)
        self.assertEqual((rows[1]["decline_bps"], rows[1]["scenario_price_usd"]), (500, 95))
        self.assertEqual((rows[2]["decline_bps"], rows[2]["scenario_price_usd"]), (501, Fraction(9499, 100)))

    def test_unknown_or_ineligible_price_never_substitutes_source_close(self):
        frozen = calc.freeze_limits([exit_row()])
        altered = [None, price_row(admissible="UNKNOWN", reason="blocked"),
                   price_row(admissible_close_usd=""), price_row(source_close_usd="101"),
                   price_row(source_rows="2"), price_row(source_status="UNKNOWN"),
                   price_row(share_factor_from_anchor="2"), price_row(cash_failure="true"),
                   price_row(basis_failure="true"), price_row(unit="EUR"),
                   price_row(signal="2020-01-31"), price_row(date="2020-03-03"),
                   price_row(security_id="DIFFERENT"), price_row(admissible_close_usd=100.0)]

        class NoDepth:
            @staticmethod
            def minimum(*args):
                raise AssertionError("depth must not be called without an admissible price")

        for price in altered:
            with self.subTest(price=price):
                rows = calc.scenarios(frozen, {"TEST.ID": price}, NoDepth)
                self.assertEqual(len(rows), 3)
                for row in rows:
                    self.assertEqual(row["price_status"], "UNKNOWN")
                    self.assertTrue(row["price_reason"])
                    for field in ("first_price_usd", "last_admissible_bps", "first_inadmissible_bps",
                                  "decline_bps", "scenario_price_usd", "required_first_shares"):
                        self.assertEqual(row[field], "UNKNOWN")
                if price and price.get("reason") == "blocked":
                    self.assertEqual(rows[0]["source_reason"], "blocked")
                    self.assertEqual(rows[0]["admissible"], "UNKNOWN")
                    self.assertEqual(rows[0]["source_status"], "conditional_nominal_vendor_close")

    def test_price_below_limit_has_no_invented_boundary(self):
        frozen = calc.freeze_limits([exit_row(mark_usd="120")])

        class NoDepth:
            @staticmethod
            def minimum(*args):
                raise AssertionError("price below limit must not call depth")

        rows = calc.scenarios(frozen, {"TEST.ID": price_row()}, NoDepth)
        self.assertEqual((rows[0]["decline_bps"], rows[0]["scenario_price_usd"],
                          rows[0]["limit_relation"]), (0, 100, "BELOW"))
        for row in rows:
            self.assertEqual(row["last_admissible_bps"], "UNKNOWN")
            self.assertEqual(row["first_inadmissible_bps"], "UNKNOWN")
            self.assertEqual(row["required_first_shares"], "UNKNOWN")
        self.assertEqual([r["decline_bps"] for r in rows[1:]], ["UNKNOWN", "UNKNOWN"])

    def test_minimum_matches_enumeration_for_small_sell_orders(self):
        for quantity in range(1, 14):
            for first in ("95", "95.01", "96", "100"):
                frozen = calc.freeze_limits([exit_row(shares=str(quantity))])
                row = calc.scenarios(frozen, {"TEST.ID": price_row(
                    source_close_usd=first, admissible_close_usd=first)}, depth)[0]
                p, limit = Fraction(first), Fraction(95)
                costs = [Fraction(10000 * (quantity - k), quantity) * (p - limit) / p
                         for k in range(quantity + 1)]
                minimum = next(k for k, cost in enumerate(costs) if cost <= 10)
                self.assertEqual(row["required_first_shares"], minimum)
                self.assertEqual(row["worst_bps"], costs[minimum])
                if minimum:
                    self.assertEqual(row["previous_first_shares"], minimum - 1)
                    self.assertEqual(row["previous_worst_bps"], costs[minimum - 1])
                else:
                    self.assertEqual(row["previous_first_shares"], "NOT_APPLICABLE")


class CoverageTests(unittest.TestCase):
    def test_partial_and_full_depth_are_distinct(self):
        rows = {r["case"]: r for r in calc.cases(depth)}
        short, full = rows["one_share_short"], rows["full_depth_above_10bps"]
        self.assertEqual((short["modeled_covered_shares"], short["modeled_uncovered_shares"],
                          short["full_coverage_status"]), (9, 1, "NOT_PROVEN"))
        self.assertEqual(short["partial_worst_average_usd"], 100)
        self.assertEqual(short["full_worst_average_usd"], "UNKNOWN")
        self.assertEqual((full["full_coverage_status"], full["full_threshold_status"],
                          full["partial_worst_bps"]), ("CONDITIONAL_SUFFICIENT", "ABOVE_10_BPS", 50))
        self.assertEqual(full["full_worst_average_usd"], Fraction(199, 2))

    def test_equal_limit_unknown_volume_exact_threshold_and_one_share(self):
        rows = {r["case"]: r for r in calc.cases(depth)}
        equal = rows["equal_limit_unknown_first"]
        self.assertEqual((equal["first_depth_status"], equal["full_coverage_status"],
                          equal["full_worst_average_usd"], equal["full_threshold_status"]),
                         ("UNKNOWN", "CONDITIONAL_SUFFICIENT", 100, "WITHIN_10_BPS"))
        unknown = rows["unknown_total_depth"]
        self.assertEqual((unknown["total_depth_status"], unknown["full_coverage_status"],
                          unknown["full_worst_average_usd"]), ("UNKNOWN", "UNKNOWN", "UNKNOWN"))
        touch = rows["exact_10bps"]
        self.assertEqual((touch["required_first_shares"], touch["worst_bps"],
                          touch["previous_worst_bps"], touch["full_threshold_status"]),
                         (9, 10, 20, "WITHIN_10_BPS"))
        one = rows["one_share"]
        self.assertEqual((one["required_first_shares"], one["worst_bps"],
                          one["previous_worst_bps"]), (1, 0, 500))
        for row in rows.values():
            self.assertEqual(list(row), list(calc.CASE_FIELDS))
            self.assertEqual((row["observed_depth"], row["actual_execution"],
                              row["actual_slippage"], row["scope"], row["authorization"]),
                             ("UNKNOWN", "UNKNOWN", "UNKNOWN", "TEST_ONLY", "NOT_GRANTED"))


if __name__ == "__main__":
    unittest.main()
