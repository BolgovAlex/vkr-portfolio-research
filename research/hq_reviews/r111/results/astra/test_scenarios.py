"""Точные малые примеры и проверки всех выданных матриц"""

from copy import deepcopy
from fractions import Fraction as F
import importlib.util
from itertools import combinations, permutations, product
import math
from pathlib import Path
import unittest


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
spec = importlib.util.spec_from_file_location("astra_run", HERE / "run.py")
if spec is None or spec.loader is None:
    raise ImportError("run.py")
run = importlib.util.module_from_spec(spec)
spec.loader.exec_module(run)
sc = run.load("scenarios")


def direct(matrix, k):
    """Группы равных рангов и прямой перебор пар независимо от расчета по строкам"""
    columns = []
    for col in zip(*matrix):
        levels = sorted(col)
        by_value = {x: F(levels[:k].count(x), levels.count(x)) for x in set(col)}
        columns.append([by_value[x] for x in col])
    totals = [sum(a*b for a, b in zip(left, right)) for left, right in combinations(columns, 2)]
    return sum(totals, F()) / (len(totals) * len(matrix))


class SmallTests(unittest.TestCase):
    def test_modes_and_copy(self):
        matrix = [[0.1, 0.4], [0.2, 0.1], [0.3, 0.2], [0.4, 0.3]]
        before = deepcopy(matrix)
        for mode in run.MODES:
            result = sc.scenario(matrix, mode)
            self.assertIsNot(matrix, result)
            self.assertEqual(list(map(sorted, zip(*result))), list(map(sorted, zip(*matrix))))
            result[0][0] = -1.0
            self.assertEqual(matrix, before)
        self.assertEqual(sc.scenario(matrix, "SHIFT"),
                         [[0.1, 0.3], [0.2, 0.4], [0.3, 0.1], [0.4, 0.2]])
        self.assertEqual(sc.scenario(matrix, "SYNC"), matrix)
        self.assertEqual(sc.scenario(matrix, "SORT"), [[x, x] for x, _ in matrix])

    def test_ties_at_and_beside_cut(self):
        matrix = [[-1.0, -0.5], [-1.0, 0.0], [0.0, 0.1], [0.1, 0.2]]
        self.assertEqual(sc.exact_tail(matrix, 1), (F(1, 8), 1))
        self.assertEqual(sc.exact_tail(matrix, 2), (F(1, 2), 0))
        self.assertEqual(sc.tail(matrix, 4), 1.0)
        self.assertEqual(sc.tail([[-1.0, 0.0]], 1), 1.0)
        almost = [[math.nextafter(0.0, 1.0), -0.5], [0.0, 0.0]]
        self.assertEqual(sc.exact_tail(almost, 1), (F(0), 0))
        self.assertIsNone(sc.tail([[0.0]], 1))
        self.assertIsNone(sc.tail([[], []], 1))

    def test_constant_column(self):
        matrix = [[-0.1, 0.0], [0.2, 0.0], [0.3, 0.0]]
        for k in (1, 2):
            for mode in run.MODES:
                x = sc.scenario(matrix, mode)
                self.assertEqual(sc.exact_tail(x, k), (F(k, 3)**2, 1))
        self.assertEqual(sc.exact_tail([[0.0, 0.0]] * 4, 2), (F(1, 4), 2))

    def test_permutation_and_shift_are_different(self):
        a = [[-0.4, 0.0], [0.0, 0.1], [0.1, 0.4], [0.4, -0.3]]
        shift = sc.scenario(a, "SHIFT")
        self.assertEqual(sc.tail(a, 1), 0.0)
        self.assertEqual(sc.tail(a[::-1], 1), 0.0)
        self.assertEqual(sc.tail(shift, 1), 0.25)
        self.assertEqual(sc.tail(shift[::-1], 1), 0.25)
        self.assertEqual(sc.tail(sc.scenario(a[::-1], "SHIFT"), 1), 0.0)

    def test_finite_all_permutations(self):
        # Ровно 6^3 сочетаний индексов с одинаковой кратностью, случайных проб нет
        cols = ((0.0, 0.0, 0.1), (0.2, 0.1, 0.3), (0.5, 0.2, 0.5))
        ordered = [list(row) for row in zip(*map(sorted, cols))]
        for k in (1, 2):
            values = []
            for group in product(*(permutations(c) for c in cols)):
                m = [list(row) for row in zip(*group)]
                expected = direct(m, k)
                self.assertEqual(sc.tail(m, k), float(expected))
                values.append(expected)
            self.assertEqual(sum(values) / len(values), F(k, 3)**2)
            self.assertEqual(max(values), direct(ordered, k))
            self.assertLess(max(values), F(k, 3))

    def test_transfer_ties_and_identity(self):
        matrix = [[0.0, 0.2], [-0.1, 0.0], [0.0, 0.1]]
        snapshot = deepcopy(matrix)
        self.assertEqual(sc.transfer(matrix, sc.scenario(matrix, "SORT")), matrix)
        target = [[0.1, 0.2], [0.2, 0.3], [0.3, 0.4]]
        new = sc.transfer(matrix, target)
        self.assertEqual(new, [[0.2, 0.4], [0.1, 0.2], [0.3, 0.3]])
        self.assertEqual(sc.scenario(new, "SORT"), target)
        self.assertEqual(matrix, snapshot)
        rows = {r["example"]: r for r in run.synthetic(sc)}
        self.assertEqual(rows["EARLY_FIRST"]["tail"], F(1, 4))
        self.assertEqual(rows["LATE_FIRST"]["tail"], 0)
        self.assertEqual(rows["TIED_SOURCE"]["tail"], F(1, 8))

    def test_invalid_inputs(self):
        for matrix in (None, [], [[0.0], []], [(0.0, 0.0)], [[None, 0.0]], [[0, 0.0]],
                       [[True, 0.0]], [[-1.1, 0.0]], [[math.inf, 0.0]], [[0.0, math.nan]]):
            with self.assertRaises(ValueError):
                sc.scenario(matrix, "SYNC")
            with self.assertRaises(ValueError):
                sc.tail(matrix, 1)
        m = [[0.1, 0.1], [0.0, 0.2]]
        for k in (-1, 0, 3, 1.0, True):
            with self.assertRaises(ValueError):
                sc.tail(m, k)
        with self.assertRaises(ValueError):
            sc.scenario(m, "REVERSE")
        for wrong in (m, [[0.1], [0.2]], [[0.1, 0.1]]):
            with self.assertRaises(ValueError):
                sc.transfer(m, wrong)


class DevelopmentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tables, cls.info = run.calculate(ROOT)

    def test_grid_and_calendar(self):
        rows = self.tables["tails"]
        self.assertEqual(len(rows), 3150)
        self.assertEqual({(r["t"], r["group"], r["mode"], r["k"]) for r in rows},
                         set(product(range(425, 600), run.GROUPS, run.MODES, run.MASSES)))
        self.assertTrue(all(type(r["tail"]) is float and r["ties"] == 0 for r in rows))
        self.assertEqual(self.info["full_input_years"], list(range(2008, 2022)))
        self.assertEqual((self.info["matrices"], self.info["matched_rows"]), (350, 21_000))
        self.assertEqual(self.info["repeated_columns"], 0)

    def test_direct_pair_counts(self):
        # На этих срезах нет ничьих. Пересечение дат каждой пары проверяется битовыми масками
        expected = {(r["t"], r["group"], r["mode"], r["k"]): r["tail"] for r in self.tables["tails"]}
        folder = ROOT / run.REVIEW
        _, members, _ = run.frame(folder)
        for t, g, matrix in run.matrices(folder, members):
            columns = list(zip(*matrix))
            orders = [sorted(range(60), key=col.__getitem__) for col in columns]
            for k in run.MASSES:
                for mode in ("SYNC", "SHIFT"):
                    masks = [sum(1 << ((s - (7*j if mode == "SHIFT" else 0)) % 60) for s in order[:k])
                             for j, order in enumerate(orders)]
                    count = sum((x & y).bit_count() for x, y in combinations(masks, 2))
                    self.assertEqual(expected[t, g, mode, k], count / 7200)
                self.assertEqual(expected[t, g, "SORT", k], k / 60)

    def test_order_and_control(self):
        for row in self.tables["order"]:
            self.assertEqual(row["above_shift"], 175)
            self.assertEqual(row["above_sort"], 0)
        gaps = self.tables["by_date"]
        self.assertEqual(sum(r["shift_after_reverse"] != r["shift"] for r in gaps), 1004)
        for group, pairs in (("FIRST", 198), ("LAST", 200)):
            details = [r for r in self.tables["first_signal"] if r["group"] == group]
            self.assertEqual(len(details), 60)
            self.assertEqual(sum(r["joint"] for r in details), pairs)
            row = next(r for r in gaps if r["group"] == group and r["t"] == 425 and r["k"] == 6)
            self.assertEqual(sum(v["contribution"] for v in details), row["sync"])


if __name__ == "__main__":
    unittest.main()
