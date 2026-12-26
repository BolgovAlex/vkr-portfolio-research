"""Независимый перебор искусственных книг для R37"""

import importlib.util
from fractions import Fraction
from itertools import product
from pathlib import Path
import random
import sys
import unittest


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import notional


R35_PATH = HERE.parents[2] / "r35" / "results" / "terra_a" / "frontier.py"
SPEC = importlib.util.spec_from_file_location("r35_frontier", R35_PATH)
assert SPEC is not None and SPEC.loader is not None
R35 = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(R35)


def brute_rows(positions):
    """Проверка напрямую через чистую выручку, без формулы прироста"""
    rows = sorted(positions, key=lambda row: row["security_id"])
    output = []
    for vector in product(*(range(row["Q"] + 1) for row in rows)):
        value = sum(row["Q"] * row["S"] for row in rows)
        proceeds = Fraction(9997, 10000) * sum(
            k * row["P"] + (row["Q"] - k) * row["L"]
            for row, k in zip(rows, vector)
        )
        book_loss = 10000 * (1 - proceeds / value)
        individual = {}
        for row, k in zip(rows, vector):
            one_value = row["Q"] * row["S"]
            one_proceeds = Fraction(9997, 10000) * (
                k * row["P"] + (row["Q"] - k) * row["L"]
            )
            individual[row["security_id"]] = 10000 * (1 - one_proceeds / one_value)
        output.append({
            "D": sum(k * row["S"] for row, k in zip(rows, vector)),
            "vector": vector,
            "book_loss": book_loss,
            "individual": individual,
            "BOOK": book_loss <= 10,
            "PERSONAL": all(loss <= 10 for loss in individual.values()),
        })
    return rows, output


class ExactBoundariesTest(unittest.TestCase):
    def assert_witness(self, actual, expected, rows):
        self.assertEqual("FOUND", actual["status"])
        self.assertEqual(expected["D"], actual["D_cents"])
        self.assertEqual(
            dict(zip((row["security_id"] for row in rows), expected["vector"])),
            actual["allocation"],
        )
        self.assertEqual(sum(expected["vector"]), actual["quantity_sum"])
        self.assertEqual(expected["book_loss"], actual["book_loss_bps"])
        self.assertEqual(expected["individual"], actual["personal_loss_bps"])
        self.assertEqual(expected["BOOK"], actual["book_pass"])
        self.assertEqual(expected["PERSONAL"], actual["personal_pass"])

    def compare_brute(self, positions, reference_k):
        rows, states = brute_rows(positions)
        actual = notional.analyze(positions, R35, reference_k)
        for name in ("BOOK", "PERSONAL"):
            with self.subTest(criterion=name, positions=positions):
                passed = [item for item in states if item[name]]
                failed = [item for item in states if not item[name]]
                actual_criterion = actual[name]
                if passed:
                    expected_min = min(passed, key=lambda item: (item["D"], item["vector"]))
                    self.assert_witness(actual_criterion["min_pass"], expected_min, rows)
                else:
                    self.assertEqual("NO_PASS", actual_criterion["min_pass"]["status"])
                    self.assertIsNone(actual_criterion["min_pass"]["D_cents"])
                if failed:
                    expected_max = min(failed, key=lambda item: (-item["D"], item["vector"]))
                    self.assert_witness(actual_criterion["max_violation"], expected_max, rows)
                    above = [item for item in states if item["D"] > expected_max["D"]]
                    if above:
                        expected_next = min(above, key=lambda item: (item["D"], item["vector"]))
                        self.assert_witness(actual_criterion["next_D"], expected_next, rows)
                        guarantee = actual_criterion["guarantee"]
                        self.assert_witness(guarantee, expected_next, rows)
                        self.assertEqual(expected_next["D"], guarantee["from_D_cents"])
                        self.assertTrue(all(item[name] for item in above))
                    else:
                        self.assertEqual("NO_REACHABLE_ABOVE", actual_criterion["next_D"]["status"])
                        self.assertEqual("NO_REACHABLE_GUARANTEE", actual_criterion["guarantee"]["status"])
                        self.assertIsNone(actual_criterion["guarantee"]["from_D_cents"])
                else:
                    self.assertEqual("NO_VIOLATION", actual_criterion["max_violation"]["status"])
                    self.assertIsNone(actual_criterion["max_violation"]["D_cents"])
                    self.assertEqual("NO_VIOLATION", actual_criterion["next_D"]["status"])
                    self.assertIsNone(actual_criterion["next_D"]["D_cents"])
                    guarantee = actual_criterion["guarantee"]
                    self.assertEqual("ALL_D_PASS", guarantee["status"])
                    self.assertEqual(0, guarantee["from_D_cents"])
                    self.assertEqual(0, guarantee["D_cents"])
                    self.assertEqual({row["security_id"]: 0 for row in rows}, guarantee["allocation"])
                self.assertEqual("UNKNOWN", actual_criterion["guarantee"]["actual_execution"])
                self.assertEqual("CONDITIONAL_ON_Q_PER_SECURITY", actual_criterion["guarantee"]["depth_condition"])
        self.assertEqual(sum(item["BOOK"] for item in states), actual["book_pass_counts"]["all"])
        expected_count = (None if reference_k is None else sum(
            item["BOOK"] and sum(item["vector"]) == reference_k for item in states
        ))
        self.assertEqual(expected_count, actual["book_pass_counts"]["at_reference_k"])
        self.assertEqual(reference_k, actual["book_pass_counts"]["reference_k"])
        return actual

    def test_complete_enumeration_varied_synthetic_books(self):
        rng = random.Random(3701)
        for size in range(1, 5):
            for case in range(35):
                positions = []
                for index in range(size):
                    s = rng.randrange(1000, 20001)
                    limit = s - rng.randrange(31)
                    price = max(limit, s + rng.randrange(-2, 3))
                    positions.append({
                        "security_id": chr(65 + index), "Q": rng.randrange(1, 5),
                        "S": s, "L": limit, "P": price,
                    })
                rng.shuffle(positions)
                reference_k = None if case % 7 == 0 else rng.randrange(0, 4 * size + 2)
                self.compare_brute(positions, reference_k)

    def test_same_notional_different_results_and_discrete_next(self):
        positions = [
            {"security_id": "B", "Q": 1, "S": 10000, "L": 9990, "P": 10000},
            {"security_id": "A", "Q": 1, "S": 10000, "L": 9980, "P": 10000},
        ]
        actual = self.compare_brute(positions, 1)
        book = actual["BOOK"]
        self.assertEqual(10000, book["min_pass"]["D_cents"])
        self.assertEqual({"A": 1, "B": 0}, book["min_pass"]["allocation"])
        self.assertEqual(10000, book["max_violation"]["D_cents"])
        self.assertEqual({"A": 0, "B": 1}, book["max_violation"]["allocation"])
        self.assertEqual(20000, book["next_D"]["D_cents"])
        self.assertTrue(book["max_violation"]["personal_pass"] is False)

    def test_pass_can_precede_larger_violation(self):
        positions = [
            {"security_id": "A", "Q": 1, "S": 10000, "L": 9970, "P": 10000},
            {"security_id": "B", "Q": 1, "S": 20000, "L": 19990, "P": 20000},
        ]
        actual = self.compare_brute(positions, 1)
        self.assertEqual(10000, actual["BOOK"]["min_pass"]["D_cents"])
        self.assertEqual(20000, actual["BOOK"]["max_violation"]["D_cents"])
        self.assertEqual(30000, actual["BOOK"]["guarantee"]["from_D_cents"])
        self.assertTrue(actual["BOOK"]["max_violation"]["book_pass"] is False)

    def test_equal_10_is_pass_and_single_share(self):
        positions = [{"security_id": "A", "Q": 1, "S": 9997, "L": 9980, "P": 9990}]
        actual = self.compare_brute(positions, 1)
        for criterion in ("BOOK", "PERSONAL"):
            self.assertEqual(Fraction(10), actual[criterion]["min_pass"]["book_loss_bps"])
            self.assertEqual({"A": 1}, actual[criterion]["min_pass"]["allocation"])

    def test_all_pass_with_price_equal_limit(self):
        positions = [{"security_id": "A", "Q": 1, "S": 10000, "L": 9995, "P": 9995}]
        actual = self.compare_brute(positions, 0)
        for criterion in ("BOOK", "PERSONAL"):
            self.assertEqual("ALL_D_PASS", actual[criterion]["guarantee"]["status"])

    def test_no_pass_and_no_next_when_price_equal_limit(self):
        positions = [{"security_id": "A", "Q": 1, "S": 10000, "L": 9990, "P": 9990}]
        actual = self.compare_brute(positions, 1)
        for criterion in ("BOOK", "PERSONAL"):
            self.assertEqual("NO_PASS", actual[criterion]["min_pass"]["status"])
            self.assertEqual("NO_REACHABLE_ABOVE", actual[criterion]["next_D"]["status"])
            self.assertEqual("NO_REACHABLE_GUARANTEE", actual[criterion]["guarantee"]["status"])

    def test_aggregate_can_hide_personal_violation(self):
        positions = [
            {"security_id": "A", "Q": 1, "S": 10000, "L": 9990, "P": 10000},
            {"security_id": "B", "Q": 1, "S": 10000, "L": 9995, "P": 10000},
        ]
        actual = self.compare_brute(positions, 0)
        witness = actual["BOOK"]["min_pass"]
        self.assertTrue(witness["book_pass"])
        self.assertFalse(witness["personal_pass"])
        self.assertGreater(witness["personal_loss_bps"]["A"], 10)

    def test_book_pass_with_personal_impossible_at_full_quantity(self):
        positions = [
            {"security_id": "A", "Q": 1, "S": 10000, "L": 9990, "P": 9990},
            {"security_id": "B", "Q": 1, "S": 10000, "L": 10000, "P": 10000},
        ]
        actual = self.compare_brute(positions, 2)
        self.assertEqual("ALL_D_PASS", actual["BOOK"]["guarantee"]["status"])
        self.assertEqual("NO_PASS", actual["PERSONAL"]["min_pass"]["status"])
        self.assertEqual({"A": 1, "B": 1}, actual["PERSONAL"]["max_violation"]["allocation"])
        self.assertEqual("NO_REACHABLE_GUARANTEE", actual["PERSONAL"]["guarantee"]["status"])

    def test_tied_vectors_have_deterministic_order(self):
        positions = [
            {"security_id": "B", "Q": 1, "S": 10000, "L": 9990, "P": 10000},
            {"security_id": "A", "Q": 1, "S": 10000, "L": 9990, "P": 10000},
        ]
        actual = self.compare_brute(positions, 1)
        self.assertEqual({"A": 0, "B": 1}, actual["BOOK"]["min_pass"]["allocation"])
        self.assertEqual(actual, notional.analyze(list(reversed(positions)), R35, 1))

    def test_incomplete_depth_separate_from_conditional_arithmetic(self):
        positions = [
            {"security_id": "A", "Q": 2, "S": 10000, "L": 9990, "P": 10000},
            {"security_id": "B", "Q": 3, "S": 20000, "L": 19990, "P": 20000},
        ]
        result = notional.assess_coverage(positions, {"A": 1, "B": 3})
        self.assertEqual("NOT_PROVEN", result["status"])
        self.assertEqual({"A": "NOT_PROVEN", "B": "CONDITIONAL"}, result["by_security"])
        self.assertEqual("UNKNOWN", result["actual_execution"])
        self.assertEqual("UNKNOWN", notional.assess_coverage(positions, {"A": 2})["status"])
        self.assertEqual("CONDITIONAL", notional.assess_coverage(positions, {"A": 2, "B": 4})["status"])
        self.compare_brute(positions, 2)

    def test_invalid_inputs_and_bad_r35_are_rejected(self):
        row = {"security_id": "A", "Q": 1, "S": 10000, "L": 9990, "P": 10000}
        for positions in (
            [], [row, dict(row)], [dict(row, P=9989)], [dict(row, Q=0)],
            [dict(row, Q=True)], [dict(row, S=10000.0)], [dict(row, L=Fraction(9990))],
            [dict(row, security_id="")], [dict(row, P=None)],
        ):
            with self.subTest(positions=positions):
                with self.assertRaises((ValueError, TypeError)):
                    notional.analyze(positions, R35)
        for invalid in (-1, True, 1.0):
            with self.assertRaises(ValueError):
                notional.analyze([row], R35, invalid)
        for depths in ({"A": -1}, {"A": True}, {"B": 1}):
            with self.assertRaises(ValueError):
                notional.assess_coverage([row], depths)

        class BadR35:
            @staticmethod
            def at_price(*args):
                return {"status": "PASS", "min_k": 0}

        with self.assertRaises(ValueError):
            notional.analyze([row], BadR35())


if __name__ == "__main__":
    unittest.main()
