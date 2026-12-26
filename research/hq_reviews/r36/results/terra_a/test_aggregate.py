"""Исключительно искусственные входы и независимый полный перебор."""

import importlib.util
import itertools
import random
import sys
import unittest
from fractions import Fraction
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import aggregate


R35_PATH = (Path(__file__).resolve().parents[3] / "r35" / "results" /
            "terra_a" / "frontier.py")
R35_SPEC = importlib.util.spec_from_file_location("r35_frontier", R35_PATH)
r35 = importlib.util.module_from_spec(R35_SPEC)
R35_SPEC.loader.exec_module(r35)
F = Fraction


def position(security_id, q, s, limit, price):
    return {"security_id": security_id, "Q": q, "S": F(s),
            "L": F(limit), "P": F(price)}


def independent_values(positions, ks):
    mark = sum(p["Q"] * p["S"] for p in positions)
    gross = [k * p["P"] + (p["Q"] - k) * p["L"]
             for p, k in zip(positions, ks)]
    proceeds = F(9997, 10000) * sum(gross)
    loss_bps = F(10000) * (mark - proceeds) / mark
    violations = sorted(p["security_id"] for p, cash in zip(positions, gross)
                        if 10000 * (p["Q"] * p["S"] - F(9997, 10000) * cash)
                        > 10 * p["Q"] * p["S"])
    return proceeds, loss_bps, violations


def all_vectors(positions):
    return itertools.product(*(range(p["Q"] + 1) for p in positions))


def assert_witness(test, positions, witness, expected_k, *, passes):
    allocation = witness["allocation"]
    test.assertEqual(set(allocation), {p["security_id"] for p in positions})
    ks = tuple(allocation[p["security_id"]] for p in positions)
    test.assertTrue(all(type(k) is int and 0 <= k <= p["Q"]
                        for k, p in zip(ks, positions)))
    test.assertEqual(sum(ks), expected_k)
    proceeds, loss_bps, violations = independent_values(positions, ks)
    test.assertEqual(witness["net_proceeds"], proceeds)
    test.assertEqual(witness["loss_bps"], loss_bps)
    test.assertEqual(witness["violations"], violations)
    test.assertEqual(loss_bps <= 10, passes)


def compare_to_enumeration(test, positions):
    observed = aggregate.solve(positions, r35)
    enumerated = [(ks, independent_values(positions, ks))
                  for ks in all_vectors(positions)]
    passing = [(ks, values) for ks, values in enumerated if values[1] <= 10]
    minima = {}
    for row in positions:
        personal = [k for k in range(row["Q"] + 1)
                    if independent_values([row], (k,))[1] <= 10]
        minima[row["security_id"]] = min(personal) if personal else "IMPOSSIBLE"
    test.assertEqual(observed["individual_minima"], minima)
    individual_sum = ("IMPOSSIBLE" if "IMPOSSIBLE" in minima.values()
                      else sum(minima.values()))
    test.assertEqual(observed["individual_sum"], individual_sum)
    if not passing:
        test.assertEqual(observed["status"], "IMPOSSIBLE")
        test.assertEqual(observed["min_total_k"], "IMPOSSIBLE")
        test.assertEqual(observed["individual_comparison"], "NOT_APPLICABLE")
        test.assertEqual(observed["min_witness"], "NOT_APPLICABLE")
        test.assertEqual(observed["max_witness"], "NOT_APPLICABLE")
        test.assertEqual(observed["previous_witness"], "NOT_APPLICABLE")
        assert_witness(test, positions, observed["best_witness"],
                       sum(p["Q"] for p in positions), passes=False)
        test.assertEqual(observed["best_witness"]["net_proceeds"],
                         max(values[0] for _, values in enumerated))
        return

    minimum = min(sum(ks) for ks, _ in passing)
    candidates = [(ks, values) for ks, values in passing if sum(ks) == minimum]
    counts = [len(values[2]) for _, values in candidates]
    test.assertEqual(observed["status"], "PASS")
    test.assertEqual(observed["min_total_k"], minimum)
    test.assertEqual(observed["min_violations"], min(counts))
    test.assertEqual(observed["max_violations"], max(counts))
    test.assertEqual(observed["best_witness"], "NOT_APPLICABLE")
    for name in ("min_witness", "max_witness"):
        witness = observed[name]
        assert_witness(test, positions, witness, minimum, passes=True)
        test.assertEqual(len(witness["violations"]),
                         observed[name.replace("witness", "violations")])
    expected_comparison = ("NOT_APPLICABLE" if individual_sum == "IMPOSSIBLE"
                           else "EQUAL" if individual_sum == minimum else "GREATER")
    test.assertEqual(observed["individual_comparison"], expected_comparison)
    if minimum:
        previous = observed["previous_witness"]
        assert_witness(test, positions, previous, minimum - 1, passes=False)
        previous_proceeds = [values[0] for ks, values in enumerated
                             if sum(ks) == minimum - 1]
        test.assertEqual(previous["net_proceeds"], max(previous_proceeds))
    else:
        test.assertEqual(observed["previous_witness"], "NOT_APPLICABLE")


class AggregateTest(unittest.TestCase):
    def test_independent_full_enumeration(self):
        rng = random.Random(360036)
        for size in (2, 3, 4):
            for case in range(120):
                positions = []
                for index in range(size):
                    q = rng.randrange(1, 4)
                    s = F(rng.randrange(9000, 11001), 100)
                    limit = s - F(rng.randrange(0, 25), 100)
                    price = s + F(rng.randrange(-10, 11), 100)
                    price = max(price, limit)
                    positions.append(position(chr(65 + index), q, s, limit, price))
                with self.subTest(size=size, case=case):
                    compare_to_enumeration(self, positions)

    def test_two_different_witnesses_at_same_k(self):
        positions = [position("A", 2, "99.97", "99.89", "99.97"),
                     position("B", 1, "99.97", "99.91", "99.97")]
        compare_to_enumeration(self, positions)
        result = aggregate.solve(positions, r35)
        self.assertEqual((result["min_total_k"], result["min_violations"],
                          result["max_violations"]), (1, 0, 1))
        self.assertNotEqual(result["min_witness"]["allocation"],
                            result["max_witness"]["allocation"])

    def test_exact_ten_bps_and_zero_k(self):
        positions = [position("A", 1, 9997, 9990, 9990)]
        compare_to_enumeration(self, positions)
        result = aggregate.solve(positions, r35)
        self.assertEqual(result["min_total_k"], 0)
        self.assertEqual(result["min_witness"]["loss_bps"], 10)
        self.assertEqual(result["min_witness"]["violations"], [])
        self.assertEqual(result["previous_witness"], "NOT_APPLICABLE")

    def test_impossible_personal_but_possible_book(self):
        positions = [position("A", 1, 100, "99.8", "99.8"),
                     position("B", 2, 100, 100, 101)]
        compare_to_enumeration(self, positions)
        result = aggregate.solve(positions, r35)
        self.assertEqual(result["status"], "PASS")
        self.assertEqual(result["individual_minima"]["A"], "IMPOSSIBLE")
        self.assertEqual(result["individual_sum"], "IMPOSSIBLE")
        self.assertEqual(result["individual_comparison"], "NOT_APPLICABLE")
        self.assertGreaterEqual(result["min_violations"], 1)

    def test_no_gain_and_impossible_book(self):
        positions = [position("A", 2, 100, 99, 99),
                     position("B", 1, 100, 99, 99)]
        compare_to_enumeration(self, positions)
        result = aggregate.solve(positions, r35)
        self.assertEqual(result["status"], "IMPOSSIBLE")
        self.assertEqual(result["min_total_k"], "IMPOSSIBLE")

    def test_id_tie_break_and_input_order(self):
        positions = [position("B", 2, 100, "99.9", 100),
                     position("A", 2, 100, "99.9", 100)]
        first = aggregate.solve(positions, r35)
        reverse = aggregate.solve(list(reversed(positions)), r35)
        self.assertEqual(first, reverse)
        self.assertEqual(first["min_total_k"], 2)
        self.assertEqual(first["previous_witness"]["allocation"], {"A": 1, "B": 0})
        compare_to_enumeration(self, positions)

        tied_masks = [position("B", 1, 100, "99.9", 100),
                      position("A", 1, 100, "99.9", 100)]
        result = aggregate.solve(tied_masks, r35)
        self.assertEqual(result["min_total_k"], 1)
        self.assertEqual(result["min_witness"]["violations"], ["A"])
        self.assertEqual(result["max_witness"]["violations"], ["A"])
        compare_to_enumeration(self, tied_masks)

    def test_coverage_per_security_and_priority(self):
        positions = [position("A", 3, 100, 100, 100),
                     position("B", 2, 100, 100, 100)]
        for depths, expected in [({"A": 3, "B": 2}, "CONDITIONAL"),
                                 ({"A": 100, "B": 1}, "NOT_PROVEN"),
                                 ({"A": 3}, "UNKNOWN"),
                                 ({"A": 2}, "NOT_PROVEN"),
                                 ({"A": None, "B": 2}, "UNKNOWN")]:
            with self.subTest(depths=depths):
                result = aggregate.assess_coverage(positions, depths, r35)
                self.assertEqual(result["status"], expected)
                self.assertEqual(result["actual_execution"], "UNKNOWN")
        result = aggregate.assess_coverage(positions, {"A": 2}, r35)
        self.assertEqual(result["by_security"], {"A": "NOT_PROVEN", "B": "UNKNOWN"})

    def test_reject_below_limit_duplicate_and_bad_types(self):
        good = position("A", 1, 100, 99, 100)
        bad_rows = [dict(good, P=F(98)), dict(good, Q=0), dict(good, S=F(0)),
                    dict(good, security_id=""), {k: v for k, v in good.items() if k != "S"}]
        for row in bad_rows:
            with self.subTest(row=row), self.assertRaises(ValueError):
                aggregate.solve([row], r35)
        with self.assertRaises(ValueError):
            aggregate.solve([good, dict(good)], r35)
        for row in [dict(good, Q=True), dict(good, Q=F(1)), dict(good, S=100),
                    dict(good, L=99.0), dict(good, security_id=1), None]:
            with self.subTest(row=row), self.assertRaises(TypeError):
                aggregate.solve([row], r35)
        with self.assertRaises(TypeError):
            aggregate.solve((good,), r35)
        with self.assertRaises(ValueError):
            aggregate.solve([], r35)
        for depth in (True, 1.0, F(1), "1"):
            with self.subTest(depth=depth), self.assertRaises(TypeError):
                aggregate.assess_coverage([good], {"A": depth}, r35)
        with self.assertRaises(ValueError):
            aggregate.assess_coverage([good], {"A": -1}, r35)
        with self.assertRaises(TypeError):
            aggregate.assess_coverage([good], [], r35)


if __name__ == "__main__":
    unittest.main()
