"""Проверки точных остатков, границ и исходных статусов"""

import copy
import sys
import unittest
from collections import Counter
from fractions import Fraction
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
sys.path.insert(0, str(HERE))
import residual


def opportunity(day, price="10", limit=900, status="CONDITIONAL"):
    return {"date": day, "price_usd": price, "limit_cents": limit, "price_status": status}


class SimulationTests(unittest.TestCase):
    def test_one_share_never_sells_at_partial_fraction(self):
        attempts = [opportunity("2020-03-02"), opportunity("2020-04-01"), opportunity("2020-05-01")]
        first = residual.simulate(1, Fraction(9, 10), attempts, 0, event_date="2020-05-06")
        second = residual.simulate(1, Fraction(1, 2), attempts, 0, event_date="2020-05-06")
        self.assertEqual((first["eligible_opportunities"], first["integer_lot_stalls"], first["integer_residual"]), (3, 3, 1))
        self.assertEqual((first["continuous_residual"], second["continuous_residual"]), (Fraction(1, 1000), Fraction(1, 8)))
        self.assertEqual((first["integer_first_zero"], first["cap_zero_possible"], first["cap_guaranteed_zero"]), ("", "NO", "NO"))

    def test_cap_only_does_not_guarantee_zero_even_at_fraction_one(self):
        attempts = [opportunity("2020-03-02"), opportunity("2020-04-01")]
        result = residual.simulate(10, 1, attempts, 0)
        self.assertEqual((result["eligible_opportunities"], result["integer_attempts"], result["integer_residual"]), (2, 1, 0))
        self.assertEqual((result["integer_first_zero"], result["cap_first_possible_zero"]), ("2020-03-02", "2020-03-02"))
        self.assertEqual((result["cap_min_integer"], result["cap_max_integer"], result["cap_guaranteed_zero"]), (0, 10, "NO"))
        self.assertEqual(result["cap_first_guaranteed_zero"], "")

    def test_price_and_lot_effects_are_exact_and_separate(self):
        attempts = [opportunity("2020-03-02"), opportunity("2020-04-01", "8"), opportunity("2020-05-01")]
        result = residual.simulate(10, Fraction(1, 2), attempts, 0)
        self.assertEqual((result["opportunities"], result["eligible_opportunities"], result["integer_residual"]), (3, 2, 3))
        self.assertEqual(result["continuous_residual"], Fraction(5, 2))
        self.assertEqual(result["continuous_all_prices_pass"], Fraction(5, 4))
        self.assertEqual(result["price_effect_continuous"], Fraction(5, 4))
        self.assertEqual(result["lot_effect"], Fraction(1, 2))
        self.assertEqual(result["continuous_all_prices_pass"] + result["price_effect_continuous"] + result["lot_effect"], 3)

    def test_equality_passes_without_rounding_and_zero_price_fails(self):
        attempts = [opportunity("2020-03-02", "20", 1900)]
        self.assertEqual(residual.simulate(5, 1, attempts, 500)["integer_residual"], 0)
        self.assertEqual(residual.simulate(5, 1, attempts, 501)["integer_residual"], 5)
        self.assertEqual(residual.simulate(5, 1, [opportunity("2020-03-02", "20", 0)], 10000)["integer_residual"], 5)

    def test_unknown_is_not_no_price_or_zero_quantity(self):
        attempts = [opportunity("2020-03-02", "", 900, "UNKNOWN"), opportunity("2020-04-01")]
        result = residual.simulate(10, Fraction(1, 2), attempts, 0)
        self.assertEqual((result["status"], result["unknown_opportunities"], result["integer_residual"], result["continuous_residual"]),
                         ("UNKNOWN", 1, None, None))
        with self.assertRaises(residual.Stop):
            residual.simulate(10, 1, [opportunity("2020-03-02", "10", 900, "UNKNOWN")], 0)

    def test_missing_and_invalid_limits_return_keyed_stop(self):
        for limit in ("", None, -1, "-1", "1.5", False, " 900", "0900"):
            item = opportunity("2020-03-02", "10", limit)
            with self.subTest(limit=limit), self.assertRaises(residual.Stop) as caught:
                residual.simulate(1, 1, [item], 0)
            self.assertEqual((caught.exception.action, caught.exception.key),
                             ("verify_opportunity", {"date": "2020-03-02"}))
        missing = opportunity("2020-03-02")
        del missing["limit_cents"]
        with self.assertRaises(residual.Stop) as caught:
            residual.simulate(1, 1, [missing], 0)
        self.assertEqual((caught.exception.action, caught.exception.key),
                         ("verify_opportunity", {"date": "2020-03-02"}))
        for limit in (0, "0", 900, "900"):
            with self.subTest(valid_limit=limit):
                result = residual.simulate(1, 1, [opportunity("2020-03-02", "10", limit)], 0)
                self.assertEqual((result["status"], result["integer_residual"]), ("CONDITIONAL", 0))
        unknown = residual.simulate(1, 1, [opportunity("2020-03-02", "", "", "UNKNOWN")], 0)
        self.assertEqual((unknown["status"], unknown["integer_residual"]), ("UNKNOWN", None))

    def test_invalid_opportunity_preserves_known_date_in_stop(self):
        day = "2020-03-02"
        cases = (
            ([opportunity(day, "10", 900, "INVALID")], None),
            ([opportunity(day, "10", 900, "UNKNOWN")], None),
            ([opportunity(day, "invalid", 900)], None),
            ([opportunity(day, "", 900)], None),
            ([opportunity(day, "0", 900)], None),
            ([opportunity(day, "-1", 900)], None),
            ([opportunity(day), opportunity(day)], None),
            ([opportunity(day)], day),
        )
        for attempts, event_date in cases:
            with self.subTest(attempts=attempts, event_date=event_date), self.assertRaises(residual.Stop) as caught:
                residual.simulate(1, 1, attempts, 0, event_date=event_date)
            self.assertEqual((caught.exception.action, caught.exception.key),
                             ("verify_opportunity", {"date": day}))

    def test_strict_dates_quantity_and_rational_inputs(self):
        first, later = opportunity("2020-03-02"), opportunity("2020-04-01")
        for attempts in ([first, first], [later, first], [opportunity("2021-01-04")]):
            with self.subTest(attempts=attempts), self.assertRaises(residual.Stop):
                residual.simulate(1, 1, attempts, 0)
        with self.assertRaises(residual.Stop):
            residual.simulate(1, 1, [later], 0, event_date="2020-04-01")
        for initial, fraction, bp in ((True, 1, 0), (0, 1, 0), (1, 0.9, 0), (1, 2, 0), (1, 1, True), (1, 1, 10001)):
            with self.subTest(initial=initial, fraction=fraction, bp=bp), self.assertRaises(residual.Stop):
                residual.simulate(initial, fraction, [first], bp)

    def test_exact_archived_fraction_can_reduce_part_of_position(self):
        result = residual.simulate(111, Fraction(4, 111), [opportunity("2020-02-03", "95.84", 9030)], 0)
        self.assertEqual((result["integer_residual"], result["continuous_residual"]), (107, Fraction(107)))


class IntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = residual._read_sources(lambda path: (ROOT / path).read_bytes())
        cls.result = residual.build(lambda path: (ROOT / path).read_bytes())

    def test_complete_real_grid_and_exclusions(self):
        rows, excluded = self.result["residuals"], self.result["excluded"]
        self.assertEqual((len(rows), len(excluded)), (810, 4))
        self.assertEqual(Counter(row["group"] for row in excluded), {"ACTIVE": 3, "BASIS": 1})
        self.assertEqual(sorted(row["excluded_opportunities"] for row in excluded), [0, 0, 0, 5])
        self.assertTrue(all(row["status"] == "CONDITIONAL" and row["scope"] == "TEST_ONLY" and
                            row["source_price_status"] == "UNKNOWN" and row["source_event_status"] == "STOP" and
                            row["authorization"] == "NOT_GRANTED" for row in rows))
        self.assertTrue(all(row["source_price_status"] == "UNKNOWN" and row["source_event_status"] == "STOP" and
                            row["authorization"] == "NOT_GRANTED" for row in excluded))

    def test_full_fraction_matches_nine_fixed_budget_counts(self):
        rows = self.result["residuals"]
        counts = []
        for bp in (0, 125, 303, 521, 765, 786, 792, 872, 905):
            selected = [row for row in rows if row["common_drop_bp"] == bp and row["initial_shares"] == 1 and row["fill_fraction"] == "1"]
            self.assertEqual(len(selected), 10)
            counts.append(sum(row["integer_residual"] == 0 for row in selected))
        self.assertEqual(counts, [10, 9, 8, 7, 6, 5, 5, 4, 0])

    def test_real_partial_fill_examples_and_effects(self):
        rows = self.result["residuals"]
        for fraction in ("9/10", "1/2"):
            selected = [row for row in rows if row["fill_fraction"] == fraction]
            self.assertEqual(len(selected), 270)
            self.assertTrue(all(row["integer_residual"] > 0 and row["continuous_residual"] > 0 and
                                row["cap_guaranteed_zero"] == "NO" for row in selected))
            self.assertEqual(sum(row["lot_effect"] > 0 for row in selected), 104)
        dte = next(row for row in rows if row["symbol"] == "DTE" and row["event_date"] == "2020-12-18" and
                   row["common_drop_bp"] == 0 and row["initial_shares"] == 1 and row["fill_fraction"] == "9/10")
        self.assertEqual((dte["opportunities"], dte["eligible_opportunities"], dte["integer_residual"], dte["continuous_residual"]),
                         (10, 9, 1, Fraction(1, 10**9)))

    def test_tampered_hash_and_duplicate_input_stop(self):
        with self.assertRaises(residual.Stop) as caught:
            residual.build(lambda path: (ROOT / path).read_bytes() + (b"x" if path == residual.BUDGETS else b""))
        self.assertEqual(caught.exception.key["path"], residual.BUDGETS)
        changed = copy.deepcopy(self.data)
        changed[residual.BOUNDS].append(dict(changed[residual.BOUNDS][0]))
        with patch.object(residual, "_read_sources", return_value=changed), self.assertRaises(residual.Stop):
            residual.build(lambda _: b"")

    def test_unknown_attempt_and_future_attempt_do_not_become_no_fill(self):
        for kind in ("unknown", "future", "before_exit", "bad_boundary"):
            changed = copy.deepcopy(self.data)
            row = next(item for item in changed[residual.BOUNDS] if item["record_type"] == "ATTEMPT" and item["symbol"] == "DTE")
            if kind == "unknown":
                row["price_status"], row["price_usd"] = "UNKNOWN", ""
            elif kind == "future":
                row["attempt_date"] = row["event_date"]
            elif kind == "before_exit":
                row["attempt_signal"] = "2020-01-31"
            else:
                row["first_not_full_bp"] = "0"
            with self.subTest(kind=kind), patch.object(residual, "_read_sources", return_value=changed), self.assertRaises(residual.Stop):
                residual.build(lambda _: b"")


if __name__ == "__main__":
    unittest.main(verbosity=2)
