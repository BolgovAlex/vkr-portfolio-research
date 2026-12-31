"""Вымышленные планы. Номиналы заданы явно, вызовов решателя нет"""

import sys
import unittest
from fractions import Fraction as Q
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r149 import feed
from r149.results.astra.api import certificate
from r149.results.astra.run import SIGNAL, inspect


def sample(a, c, e, due=".75", remaining=".75") -> dict:
    return dict(a=tuple(map(Q, a)), c=tuple(map(Q, c)), e=Q(e),
                due=Q(due), remaining=Q(remaining), plans={})


def given(row, star, pct, j, k, factor):
    def plan(q, level):
        return feed.point(row, tuple(map(Q, q)), level)

    row["plans"][100] = dict(best=plan(star, 100))
    pair = dict(best=plan(j, pct), simple=dict(**plan(k, pct), factor=Q(factor)))
    row["plans"][pct] = pair
    return pair


def retention(pct) -> dict:
    # Полная цель упирается во второй срок при h = 8% входящего капитала
    row = sample((".09",) + (".08",) * 7, (".09",) + (0,) * 7, ".91", remaining=".77810")
    star = (".08",) * 8
    alpha = Q(pct, 100) * Q(999, 1001)
    j = (".09",) + (Q(".91") * alpha / 7,) * 7
    k = (".08",) + (Q(".92") * alpha / 7,) * 7
    given(row, star, pct, j, k, Q(".92") * alpha / Q(".56"))
    return row


class TestCash(unittest.TestCase):
    def test_strict_gain_without_purchases(self):
        row = retention(0)
        pair = row["plans"][0]
        self.assertEqual(row["plans"][100]["best"]["margins"][1], 0)
        self.assertEqual(certificate(row), dict(status="OK", same_buys=True, saved_sales=True))
        rec = inspect(row, 0)
        self.assertTrue(rec["dry_without_buys"] and rec["strict_gain"] and rec["lower_cost"])
        self.assertEqual(pair["best"]["stock"] - pair["simple"]["stock"], Q(".01"))

    def test_partial_counterexample(self):
        row = retention(50)
        j, k = (row["plans"][50][name] for name in ("best", "simple"))
        self.assertEqual(k["sells"] - j["sells"], Q(1, 100))
        self.assertEqual(k["buys"] - j["buys"], Q(999, 200200))
        self.assertEqual(j["stock"] - k["stock"], Q(1003, 200200))
        rec = inspect(row, 50)
        self.assertTrue(rec["strict_gain"] and rec["fewer_buys"])
        self.assertFalse(rec["same_buys"] or rec["saved_sales"])

    def test_plateau_different_vectors(self):
        row = sample((".09", ".06", ".03"), (".08", 0, 0), ".88997")
        given(row, row["a"], 0, (".08", ".02", ".01"), (".083", ".018", ".009"), ".3")
        rec = inspect(row, 0)
        self.assertTrue(rec["tie_different"] and rec["earlier_ceiling"])
        self.assertFalse(rec["lower_cost"])
        self.assertTrue(certificate(row)["saved_sales"])

    def test_earlier_ceiling_same_vector(self):
        row = sample((".08",), (0,), ".97998")
        given(row, row["a"], 0, (".02",), (".02",), ".25")
        rec = inspect(row, 0)
        self.assertTrue(rec["earlier_ceiling"] and rec["same_vector"])
        self.assertFalse(rec["tie_different"])

    def test_exact_funding_and_all_proceeds(self):
        row = sample((".08",), (0,), ".91992")
        for pct in (0, 50, 100):
            given(row, row["a"], pct, row["a"], row["a"], 1)
            rec = inspect(row, pct)
            self.assertTrue(rec["same_vector"] and not rec["cut"])
        self.assertEqual(row["plans"][0]["simple"]["free"], 0)

    def test_zero_and_stop(self):
        row = sample((".08",), (0,), "1", remaining=".999")
        given(row, (0,), 0, (0,), (0,), 1)
        self.assertTrue(inspect(row, 0)["dry_without_buys"])
        row["remaining"] += Q(1, 10**18)
        row["plans"] = {0: None, 100: None}
        self.assertEqual(inspect(row, 0)["status"], "STOP")
        self.assertEqual(certificate(row), dict(status="STOP", same_buys=None, saved_sales=None))

    def test_api_checks_both_equalities(self):
        row = retention(0)
        j = row["plans"][0]["best"]
        j["buys"] += Q(1, 10**18)
        self.assertEqual(certificate(row), dict(status="OK", same_buys=False, saved_sales=True))
        j["stock"] += Q(1, 10**18)
        self.assertFalse(certificate(row)["saved_sales"])
        self.assertNotIn("r", SIGNAL)


if __name__ == "__main__":
    unittest.main()
