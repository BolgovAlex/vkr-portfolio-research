from copy import deepcopy
from fractions import Fraction as Q
import unittest
from unittest.mock import patch

from api import BUDGET, BOOKS, balances, frame, mark, outcomes, stage_risk
from app import EXAMPLE, _signal, quote
from run import calculate


def fixed_example():
    _, book, paths = _signal(EXAMPLE)
    chosen = tuple(map(Q, EXAMPLE["proposal"]))
    prop, final = balances(book, book["prop"])
    book.update(status="ALLOC", chosen=chosen, target_risk=stage_risk(paths, final),
                prop_risk=stage_risk(paths, prop))
    return book, paths


def row(i, book, paths, actual):
    return {"day": f"TEST_{i}", "end": f"TEST_{i+1}", "ready": True,
            "paths": paths, "books": dict.fromkeys(BOOKS, book), "actual": actual}


class TestOutcomes(unittest.TestCase):
    def test_exact_replacement_and_accounting(self):
        report = quote(EXAMPLE)
        self.assertEqual(report["status"], "ALLOC")
        self.assertEqual(report["first_nominal_percent"], "1")
        self.assertEqual(report["prop_risk_percent"], "5.39074991")
        self.assertEqual(report["first"]["risk_pct"], "4.94834991")
        self.assertEqual(report["first"]["cash_pct"], "0")
        self.assertEqual(report["first"]["receivable_pct"], "93.47165009")
        self.assertEqual(report["canceled_second_cash_after_credit_pct"], "93.47165009")
        self.assertEqual(report["final"]["cash_pct"], "81.96820009")
        self.assertEqual(report["final"]["receivable_pct"], "0")
        self.assertEqual(report["second_before_credit"], "WAIT_CREDIT")

    def test_only_staged_outcomes_and_strict_fee_flip(self):
        book, paths = fixed_example()
        good = row(0, book, paths, (Q(0), Q(1, 10000), Q(0)))
        equal_before_fee = row(1, book, paths, (Q(0),)*3)
        not_staged = frame((Q(0),), Q(0), (Q(8, 100),))
        no_move = {"H": [(Q(0),)], "B": [(Q(0),)]}
        prop, end = balances(not_staged, not_staged["prop"])
        not_staged.update(status="PROP", chosen=not_staged["prop"],
                          target_risk=stage_risk(no_move, end), prop_risk=stage_risk(no_move, prop))
        result = outcomes([good, equal_before_fee, row(2, not_staged, no_move, (Q(-1),))])["H"]
        self.assertEqual((result["active"], result["staged"]), (3, 2))
        self.assertEqual((result["better"], result["same"], result["worse"]), (2, 0, 0))
        self.assertEqual(result["fee_flip"], 1)
        self.assertEqual((result["hits_first"], result["hits_final"]), (0, 0))

    def test_exact_loss_boundary_and_no_double_claim(self):
        book, paths = fixed_example()
        first, final = balances(book, book["chosen"])
        actual = ((first.fee - BUDGET) / first.stock[0], Q(0), Q(0))
        n_first, _ = mark(first, actual)
        self.assertEqual(n_first, Q(19,20))
        self.assertEqual(mark(final, actual)[0], 1 - final.fee + final.stock[0] * actual[0])
        result = outcomes([row(0, book, paths, actual)])["M"]
        self.assertEqual((result["hits_first"], result["hits_final"]), (1, 1))

    def test_unknown_candidate_unique_stop_and_no_future(self):
        missing = dict(EXAMPLE)
        del missing["proposal"]
        report = quote(missing)
        self.assertEqual(report["status"], "UNKNOWN")
        self.assertNotIn("records", report)
        invalid = quote(dict(EXAMPLE, proposal=["0", "0.001", "0"]))
        self.assertEqual(invalid["status"], "UNKNOWN")
        self.assertNotIn("records", invalid)
        unique = quote(dict(missing, cash="0", exit="0.935"))
        self.assertEqual(unique["status"], "STOP")
        self.assertNotIn("records", unique)
        wrong = deepcopy(EXAMPLE)
        wrong["paths"]["B"][0][1] = None
        with self.assertRaises(ValueError):
            quote(wrong)
        with self.assertRaises(ValueError):
            quote(dict(EXAMPLE, actual=["0", "0", "0"]))

    def test_rejected_plan_never_reads_actual_and_stop_payload(self):
        book, paths = fixed_example()
        data = row(0, dict(book, status="STOP", chosen=None), paths, None)
        del data["actual"]
        result = outcomes([data])
        self.assertEqual(result["H"]["stop"], 1)
        self.assertEqual(result["H"]["staged"], 0)
        self.assertEqual(result["H"]["active"], 1)
        self.assertEqual(result["H"]["prop"] + result["H"]["alloc"], 0)
        with patch("run._panel", return_value=[]):
            stopped = calculate("TEST")
        self.assertEqual(stopped["status"], "STOP")
        self.assertIsNone(stopped["result"])


if __name__ == "__main__":
    unittest.main()
