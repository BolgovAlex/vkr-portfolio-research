"""Изолированные авторские проверки"""
from fractions import Fraction as Q
import math
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from compare import decompose, evaluate
from inputs import MODES, unique, validate_matrix
from portfolio import Book, portfolio
from run import compare

BOOK = Book(Q(100), Q(100), {"a": Q(1, 4), "b": Q(1, 2)})
ROWS = tuple((Q(j-25, 100), Q(5-j, 200)) for j in range(60))


class Tests(unittest.TestCase):
    def test_equal_inputs(self):
        books = dict.fromkeys("HBM", BOOK)
        weights = [dict(portfolio=p, active="True", security_id=s) for p in books for s in "ab"]
        matrices: dict[tuple[str, str], tuple] = {(i, f): (("a", "b"), ROWS) for i in MODES for f in "HB"}
        tables, stopped = compare(books, weights, matrices)
        self.assertFalse(stopped)
        self.assertEqual(len(tables["scenarios"]), 720)
        self.assertEqual(len(tables["cross"]), 12)
        self.assertTrue(all(r["difference_bp"] == 0 for r in tables["pairs"]))
        for row in tables["decomposition"]:
            self.assertEqual([row[k+"_bp"] for k in ("forecast", "portfolio", "total")], [0, 0, 0])

    def test_permutations(self):
        score, gross, _ = evaluate(BOOK, ("a", "b"), ROWS)
        actual = evaluate(BOOK, ("b", "a"), tuple((b, a) for a, b in reversed(ROWS)))
        self.assertEqual(actual, (score, tuple(reversed(gross)), []))
        changed = tuple((a, 2*b) for a, b in ROWS)
        self.assertNotEqual(score, evaluate(BOOK, ("a", "b"), changed)[0])

    def test_missing_and_zero(self):
        only_a = tuple((a,) for a, _ in ROWS)
        self.assertEqual(evaluate(BOOK, ("a",), only_a), (None, (), ["b"]))
        bad = ((None, Q(0)),) + ROWS[1:]
        self.assertEqual(evaluate(BOOK, ("a", "b"), bad), (None, (), ["a"]))
        flat = Book(Q(100), Q(100), {"a": Q(0)})
        self.assertEqual(evaluate(flat, ("b",), only_a), (0, (1,)*60, []))

    def test_partial_stop(self):
        books = dict(H=BOOK, B=Book(Q(100), Q(100), {"a": Q(1, 4)}), M=BOOK)
        matrices: dict[tuple[str, str], tuple] = {(i, f): (("a", "b"), ROWS) for i in MODES for f in "HB"}
        matrices["once", "B"] = (("a",), tuple((a,) for a, _ in ROWS))
        tables, stopped = compare(books, [], matrices)
        self.assertEqual([r["portfolio"] for r in stopped], ["H", "M"])
        self.assertEqual(len(tables["scenarios"]), 600)
        self.assertEqual([r["check"] for r in tables["decomposition"][-3:]], ["STOP", "PASS", "STOP"])
        self.assertEqual(sum(r["below_one"] is None for r in tables["cross"]), 2)

    def test_full_turnover(self):
        before = dict(nav_usd="100", settled_usd="55", rights_usd="5", unsettled_usd="0", equity_usd="40")
        positions = {"a": dict(shares="4", mark_usd="10", value_usd="40", active="True"),
                     "b": dict(shares="0", mark_usd="5", value_usd="0", active="True")}
        mark = dict(full_nav_usd="99.991", full_equity_usd="30", full_settled_usd="44.997",
                    full_unsettled_usd="19.994", rights_usd="5")
        book, summary, _ = portfolio("H", before, mark, positions, {"b": 2, "a": -2})
        self.assertEqual(summary["commission_usd"], Q("0.009"))
        self.assertEqual(book.weights, {"a": Q(20000, 99991), "b": Q(10000, 99991)})
        score, gross, _ = evaluate(book, ("a", "b"), ((Q(0), Q(0)),)*60)
        self.assertEqual(gross, (Q(99991, 100000),)*60)
        if score is None:
            self.fail("Нет оценки при известных доходностях")
        self.assertAlmostEqual(float(score), 10000*math.log1p(-0.00009), places=13)
        self.assertEqual(evaluate(book, ("a", "b"), ((Q("0.1"), Q("-0.05")),)*60)[1],
                         (Q("1.01491"),)*60)
        with self.assertRaisesRegex(ValueError, "commission"):
            portfolio("H", before, dict(mark, full_settled_usd="44.998", full_unsettled_usd="19.993"),
                      positions, {"a": -2, "b": 2})

    def test_no_changes(self):
        before = dict(nav_usd="100", settled_usd="40", rights_usd="0", unsettled_usd="0", equity_usd="60")
        positions = {"a": dict(shares="3", mark_usd="20", value_usd="60", active="True")}
        mark = dict(full_nav_usd="100", full_equity_usd="60", full_settled_usd="40",
                    full_unsettled_usd="0", rights_usd="0")
        book, summary, _ = portfolio("B", before, mark, positions, {"a": 0})
        self.assertEqual(summary["commission_usd"], 0)
        self.assertEqual(evaluate(book, ("a",), ((Q(0),),)*60)[1], (1,)*60)

    def test_exact_paths(self):
        scores = {tuple(k): Q(v, 7) for k, v in zip(("HH", "BH", "HB", "BB"), (10, 4, 17, 18))}
        first, second, avg = decompose("once", scores)
        self.assertEqual((first["forecast_bp"], first["portfolio_bp"]), (Q(-6, 7), 2))
        self.assertEqual((second["forecast_bp"], second["portfolio_bp"]), (Q(1, 7), 1))
        self.assertEqual((avg["forecast_bp"], avg["portfolio_bp"]), (Q(-5, 14), Q(3, 2)))
        self.assertEqual(avg["residual_bp"], 0)

    def test_keys_and_domain(self):
        with self.assertRaisesRegex(ValueError, "key"):
            unique([{"id": "a"}]*2, "id")
        with self.assertRaisesRegex(ValueError, "duplicate"):
            evaluate(BOOK, ("a", "a"), ROWS)
        with self.assertRaisesRegex(ValueError, "log domain"):
            evaluate(Book(Q(1), Q(1), {"a": Q(1)}), ("a",), ((Q(-1),),)*60)
        with self.assertRaisesRegex(ValueError, "scale"):
            validate_matrix(["a"], b"a\n10\n", {"rows": [[0.1]]}, "")


if __name__ == "__main__":
    unittest.main(verbosity=2)
