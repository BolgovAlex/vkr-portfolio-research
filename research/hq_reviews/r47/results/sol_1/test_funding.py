"""Пороговые проверки для нескольких пакетов и сохраненных кривых"""

import csv
from fractions import Fraction as F
import json
from pathlib import Path
import sys
import unittest


ROOT = Path(__file__).resolve().parents[5]
sys.path.insert(0, str(ROOT))

from research.hq_reviews.r47.results.sol_1.funding import CashEvent, Curve, minimum_capital
from research.hq_reviews.r47.results.sol_1.inputs import FRAMES, read_sources, read_window, verified
from research.hq_reviews.r47.results.sol_1.run import CAPITAL, CAPITAL_FIELDS


class FundingTests(unittest.TestCase):
    def test_multiple_packets_release_unused_reserve(self):
        events = (
            CashEvent("RESERVE", "R1", F(100)),
            CashEvent("EXECUTE", "R1", F(70)),
            CashEvent("RECEIPT", "payment", F(5)),
            CashEvent("RESERVE", "R2", F(40)),
            CashEvent("EXECUTE", "R2", F(35)),
            CashEvent("RESERVE", "R3", F(30)),
        )
        result = minimum_capital(events)
        self.assertEqual(result.minimum, 130)
        self.assertEqual([step.minimum for step in result.timeline], [100, 70, 65, 105, 100, 130])
        self.assertEqual(result.timeline[4].reserved, 0)

    def test_receipt_must_be_available_before_reservation(self):
        first = (CashEvent("RESERVE", "R1", F(80)), CashEvent("EXECUTE", "R1", F(75)))
        second = CashEvent("RESERVE", "R2", F(40))
        credit = CashEvent("RECEIPT", "dividend", F(20))
        self.assertEqual(minimum_capital((*first, credit, second)).minimum, 95)
        self.assertEqual(minimum_capital((*first, second, credit)).minimum, 115)

    def test_exact_switch_and_open_shortfall(self):
        curve = Curve(F(80), F(30), F(40), F(80), F())
        self.assertEqual(curve.switch(), F(1, 4))
        self.assertEqual(curve.binding(F(1, 4)), "BOTH")
        self.assertEqual(curve.shortfall(F(100)), (F(3, 4), False))
        self.assertEqual(curve.minimum(F(3, 4)), 100)
        self.assertGreater(curve.minimum(F(751, 1000)), 100)
        self.assertEqual([p.binding for p in curve.segments()], ["R1", "BOTH", "R2"])
        self.assertEqual([(p.left_included, p.right_included) for p in curve.segments()],
                         [(True, False), (True, True), (False, True)])

    def test_tie_throughout_and_shortfall_at_archive(self):
        tie = Curve(F(80), F(15), F(65), F(65), F())
        self.assertIsNone(tie.switch())
        self.assertEqual(tie.segments()[0].binding, "BOTH")
        self.assertEqual(tie.shortfall(F(79)), (F(), True))
        self.assertEqual(tie.shortfall(F(80)), (None, False))
        at_end = Curve(F(80), F(10), F(64), F(70), F())
        self.assertEqual(at_end.switch(), 1)
        self.assertEqual([p.binding for p in at_end.segments()], ["R1", "BOTH"])
        self.assertEqual(at_end.shortfall(F(80)), (None, False))

    def test_invalid_debits_and_duplicate_receipts_are_refused(self):
        with self.assertRaisesRegex(ValueError, "достаточного резерва"):
            minimum_capital((CashEvent("RESERVE", "R1", F(20)), CashEvent("EXECUTE", "R1", F(21))))
        with self.assertRaisesRegex(ValueError, "поступления"):
            minimum_capital((CashEvent("RECEIPT", "FE", F()), CashEvent("RECEIPT", "FE", F())))


def read_output(path):
    with path.open(newline="", encoding="utf-8") as file:
        return list(csv.DictReader(file))


def boundary(row, key):
    return F(int(row[f"{key}_num"]), int(row[f"{key}_den"]))


def check_saved(destination):
    test = unittest.TestCase()
    raw = verified(ROOT)
    window = read_window(raw[FRAMES])
    sources = read_sources(raw, window)
    endpoints = read_output(destination / "capital.csv")
    thresholds = read_output(destination / "thresholds.csv")
    pieces = read_output(destination / "curves.csv")
    diagnostics = read_output(destination / "diagnostics.csv")
    by_endpoint = {(r["model"], r["price"], r["payout"]): r for r in endpoints}
    by_diagnostic = {(r["model"], r["price"], r["payout"]): r for r in diagnostics}
    by_curve = {(r["model"], r["payout"]): r for r in thresholds}
    test.assertEqual((len(endpoints), len(by_endpoint), len(diagnostics), len(by_diagnostic)), (12, 12, 12, 12))
    test.assertEqual((len(thresholds), len(by_curve)), (6, 6))
    for model, book in sources.items():
        for label in ("PLAN", "DELAY_ALL"):
            timely = label == "PLAN"
            paid = book.available if timely else F()
            test.assertEqual(paid, F("20.48") if timely else F())
            slope = book.r1 - book.debit1
            intercept = book.debit1 + book.r2 - paid
            threshold = by_curve[model, label]
            test.assertEqual(F(threshold["debit_worsening_usd"]), slope)
            test.assertEqual(F(threshold["minimum_increase_usd"]),
                             max(book.r1, intercept + slope) - max(book.r1, intercept))
            for price, alpha in (("ARCHIVE", 0), ("LIMIT", 1)):
                row = by_endpoint[model, price, label]
                diag = by_diagnostic[model, price, label]
                debit = book.debit1 + alpha * slope
                need = max(book.r1, debit + book.r2 - paid)
                test.assertEqual(tuple(row), CAPITAL_FIELDS)
                test.assertEqual((F(row["available_usd"]), F(row["minimum_usd"]), F(row["buffer_usd"])),
                                 (paid, need, CAPITAL - need))
                test.assertEqual((F(row["r1_usd"]), F(row["r2_usd"]), F(row["debit1_usd"])),
                                 (book.r1, book.r2, debit))
                test.assertEqual(row["scope"], window.scope)
                wrong = max(book.r1, debit + book.r2 - paid - book.sale2)
                test.assertEqual((F(diag["counterfactual_minimum_with_sale2_usd"]),
                                  F(diag["counterfactual_understatement_usd"])), (wrong, need - wrong))
                test.assertEqual(F(diag["free_after_r2_usd"]), CAPITAL - debit + paid - book.r2)
                if need <= CAPITAL:
                    test.assertEqual(F(diag["max_withdrawal_share"]), (CAPITAL - need) / CAPITAL)
                else:
                    test.assertEqual((diag["funding_status"], diag["max_withdrawal_share"]), ("PRO_FORMA", ""))

            group = [r for r in pieces if (r["model"], r["payout"]) == (model, label)]
            consecutive = [boundary(group[0], "lower_alpha"), *(boundary(r, "upper_alpha") for r in group)]
            test.assertEqual((consecutive[0], consecutive[-1]), (0, 1))
            for previous, following in zip(group, group[1:]):
                test.assertEqual(boundary(previous, "upper_alpha"), boundary(following, "lower_alpha"))
                test.assertNotEqual(previous["upper_included"], following["lower_included"])
            for piece in group:
                alpha = (boundary(piece, "lower_alpha") + boundary(piece, "upper_alpha")) / 2
                linear = intercept + alpha * slope
                test.assertEqual(F(piece["intercept_usd"]) + alpha * F(piece["slope_usd"]), max(book.r1, linear))
                binding = "BOTH" if linear == book.r1 else "R1" if linear < book.r1 else "R2"
                test.assertEqual(piece["binding"], binding)
            if threshold["shortfall_status"] == "OPEN_THRESHOLD":
                point = boundary(threshold, "shortfall_alpha")
                test.assertEqual(max(book.r1, intercept + point * slope), CAPITAL)
                test.assertGreater(max(book.r1, intercept + (point + 1) / 2 * slope), CAPITAL)
                test.assertEqual(threshold["shortfall_lower_included"], "NO")
            elif threshold["shortfall_status"] == "NONE":
                test.assertLessEqual(max(book.r1, intercept + slope), CAPITAL)
            else:
                test.assertGreater(max(book.r1, intercept), CAPITAL)

    receipt = json.loads((destination / "receipt.json").read_bytes())
    test.assertEqual((receipt["scope"], receipt["submission"], receipt["transition"],
                      receipt["actual_spendable_cash"]), ("ARCHIVE_R21", "STOP", "STOP", "UNKNOWN"))


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(FundingTests)
    if len(sys.argv) > 1:
        destination = Path(sys.argv[1])
        suite.addTest(unittest.FunctionTestCase(lambda: check_saved(destination),
                                               description="Сверка 12 опор, участков и порогов"))
    sys.exit(not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful())
