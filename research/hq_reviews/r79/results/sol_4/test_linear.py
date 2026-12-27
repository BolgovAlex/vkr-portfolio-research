import unittest
from fractions import Fraction
from typing import cast

from linear import Exact, solve_slice


class LinearCertificateTests(unittest.TestCase):
    def checked(self, matrix, rhs, anchors=None):
        answer = solve_slice(matrix, rhs, anchors)
        n = len(matrix[0])
        columns = sorted(anchors) if anchors else []
        rows = [*matrix, *[[int(i == column) for i in range(n)] for column in columns]]
        values = [*rhs, *[anchors[column] for column in columns]] if anchors else list(rhs)
        self.assertEqual(len(answer["coordinates"]), n)
        self.assertEqual(answer["nullity"], n - answer["rank"])
        self.assertEqual(len(answer["nullspace"]), answer["nullity"])
        for vector in answer["nullspace"]:
            self.assertTrue(any(vector))
            self.assertEqual([sum(a * v for a, v in zip(row, vector, strict=True)) for row in rows], [0] * len(rows))

        def combination(weights):
            self.assertEqual(len(weights), len(rows))
            return (
                [sum(weight * row[i] for weight, row in zip(weights, rows, strict=True)) for i in range(n)],
                sum(weight * value for weight, value in zip(weights, values, strict=True)),
            )

        if answer["status"] == "STOP":
            self.assertEqual(answer["augmented_rank"], answer["rank"] + 1)
            self.assertIsNone(answer["particular"])
            self.assertIsNone(answer["residuals"])
            contradiction = answer["contradiction"]
            assert contradiction is not None
            left, right = combination(contradiction["weights"])
            self.assertEqual(left, [0] * n)
            self.assertEqual(right, contradiction["residual"])
            self.assertNotEqual(right, 0)
            self.assertEqual(answer["coordinates"], ({"kind": "STOP", "value": None, "witness": None},) * n)
            return answer

        self.assertEqual(answer["status"], "OK")
        self.assertEqual(answer["rank"], answer["augmented_rank"])
        self.assertIsNone(answer["contradiction"])
        particular = answer["particular"]
        assert particular is not None
        self.assertEqual(answer["residuals"], (0,) * len(rows))
        self.assertEqual([sum(a * p for a, p in zip(row, particular, strict=True)) for row in rows], values)
        for j, coordinate in enumerate(answer["coordinates"]):
            witness = coordinate["witness"]
            if coordinate["kind"] == "DETERMINED":
                assert isinstance(witness, tuple)
                self.assertEqual(combination(witness), ([int(i == j) for i in range(n)], coordinate["value"]))
                self.assertEqual(coordinate["value"], particular[j])
                self.assertTrue(all(not direction[j] for direction in answer["nullspace"]))
            else:
                self.assertEqual(coordinate["kind"], "UNKNOWN")
                assert isinstance(witness, int)
                self.assertIsNone(coordinate["value"])
                self.assertNotEqual(answer["nullspace"][witness][j], 0)
        return answer

    def test_full_rank_with_row_swap_and_rational_rhs(self):
        answer = self.checked([[0, 0, 2], [1, 0, 3], [3, 5, 0]], [Fraction(1, 2), 7, 42])
        self.assertEqual(answer["rank"], 3)
        self.assertEqual(answer["particular"], (Fraction(25, 4), Fraction(93, 20), Fraction(1, 4)))

    def test_partial_identification_anchor_order_and_input_immutability(self):
        matrix = [[2, 1, 1, 0], [4, 2, 2, 0], [0, 0, 0, 3]]
        rhs = [8, 16, 6]
        baseline = self.checked(matrix, rhs)
        self.assertEqual((baseline["rank"], baseline["nullity"]), (2, 2))
        self.assertEqual([row["kind"] for row in baseline["coordinates"]], ["UNKNOWN"] * 3 + ["DETERMINED"])
        one_anchor = self.checked(matrix, rhs, {1: 3})
        self.assertEqual([row["kind"] for row in one_anchor["coordinates"]], ["UNKNOWN", "DETERMINED", "UNKNOWN", "DETERMINED"])
        two_anchors = self.checked(matrix, rhs, {2: 1, 1: 3})
        self.assertEqual(two_anchors["particular"], (2, 3, 1, 2))
        self.assertEqual(two_anchors, solve_slice(matrix, rhs, {1: 3, 2: 1}))
        self.assertEqual(matrix, [[2, 1, 1, 0], [4, 2, 2, 0], [0, 0, 0, 3]])
        self.assertEqual(rhs, [8, 16, 6])

    def test_inconsistent_totals_and_additional_assumption(self):
        baseline = self.checked([[1, 2], [2, 4], [0, 0]], [1, 3, 0])
        self.assertEqual((baseline["rank"], baseline["status"]), (1, "STOP"))
        matrix = [[2, 0], [0, 0], [0, 0]]
        before = self.checked(matrix, [10, 0, 0])
        self.assertEqual(before["coordinates"][0]["value"], 5)
        after = self.checked(matrix, [10, 0, 0], {0: 6})
        self.assertEqual((after["rank"], after["status"]), (1, "STOP"))

    def test_zero_rank_and_empty_column_system(self):
        empty = self.checked([[], [], []], [0, 0, 0])
        self.assertEqual((empty["rank"], empty["nullity"], empty["particular"]), (0, 0, ()))
        inconsistent = self.checked([[], [], []], [0, 1, 0])
        self.assertEqual((inconsistent["rank"], inconsistent["augmented_rank"], inconsistent["status"]), (0, 1, "STOP"))
        rank_zero = self.checked([[0, 0]] * 3, [0, 0, 0])
        self.assertEqual(rank_zero["nullspace"], ((1, 0), (0, 1)))
        self.assertEqual([row["kind"] for row in rank_zero["coordinates"]], ["UNKNOWN", "UNKNOWN"])

    def test_nonpositive_values_are_algebraically_determined(self):
        answer = self.checked([[1, 0, 0], [0, 1, 0], [0, 0, 3]], [0, -4, 1])
        self.assertEqual([row["kind"] for row in answer["coordinates"]], ["DETERMINED"] * 3)
        self.assertEqual([row["value"] for row in answer["coordinates"]], [0, -4, Fraction(1, 3)])

    def test_invalid_shapes_and_nonexact_values(self):
        with self.assertRaises(ValueError):
            solve_slice([[1], [1]], [1, 2])
        with self.assertRaises(ValueError):
            solve_slice([[1], [1, 2], [0]], [1, 2, 0])
        with self.assertRaises(ValueError):
            solve_slice([[1], [1], [0]], [1, 2, 0], {1: 3})
        with self.assertRaises(ValueError):
            solve_slice([[1], [1], [0]], cast(list[Exact], [1, 2.0, 0]))


if __name__ == "__main__":
    unittest.main()
