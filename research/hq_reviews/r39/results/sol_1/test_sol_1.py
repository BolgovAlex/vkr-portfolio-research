"""Полный малый перебор, денежная сверка и проверка интерфейса"""
from dataclasses import replace
from fractions import Fraction
from itertools import product
import json
from math import ceil, floor
from pathlib import Path
import sys
import unittest


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
sys.path.insert(0, str(ROOT))

from research.hq_reviews.r29.results.sol_1.sources import Refusal, rows as csv_rows
from research.hq_reviews.r39.results.sol_1 import run
from research.hq_reviews.r39.results.sol_1.execution import Account, Holding, analyze_book


FEE = Fraction("0.0003")


def direct(book, signed, price):
    """Пересчет по движениям компонент счета для одного вектора"""
    cash, pending = book.settled, book.unsettled
    values = {}
    for sid, held in book.holdings.items():
        fill = signed[sid]
        if price == "LIMIT" and fill:
            execution = Fraction(floor(105 * held.mark) if fill > 0 else ceil(95 * held.mark), 100)
        else:
            execution = held.mark
        turnover = abs(fill) * execution
        if fill > 0:
            cash -= turnover + turnover * FEE
        elif fill < 0:
            pending += turnover - turnover * FEE
        values[sid] = (held.shares + fill) * held.mark
    nav = cash + pending + book.rights + sum(values.values())
    return nav, cash, pending, Fraction("0.8") * nav - sum(values.values()), {
        sid: Fraction("0.1") * nav - amount for sid, amount in values.items()
    }


def small_account():
    return Account("TEST", run.SIGNAL, Fraction(890), Fraction(7), Fraction(3), {
        "A": Holding(5, Fraction(20), True), "B": Holding(0, Fraction(30), True),
        "ZERO": Holding(0, Fraction(10), True),
    })


class ArithmeticTests(unittest.TestCase):
    def test_exact_bounds_match_a_small_full_enumeration(self):
        book = small_account()
        changes = {"A": -2, "B": 2, "ZERO": 0}
        for summary, issues, witness in analyze_book(book, changes):
            with self.subTest(price=summary["price"]):
                price = summary["price"]
                all_vectors = [dict(A=-sell, B=buy, ZERO=0) for sell, buy in product(range(3), repeat=2)]
                brute = [direct(book, case, price) for case in all_vectors]
                full = direct(book, changes, price)
                self.assertEqual(Fraction(summary["full_nav_usd"]), full[0])
                self.assertEqual(Fraction(summary["full80_usd"]), full[3])
                self.assertEqual(Fraction(summary["full10_usd"]), min(full[4].values()))
                self.assertEqual(Fraction(summary["worst80_usd"]), min(row[3] for row in brute))
                self.assertEqual(Fraction(summary["worst10_usd"]), min(value for row in brute for value in row[4].values()))
                for row in issues:
                    sid = row["security_id"]
                    self.assertEqual(Fraction(row["worst10_usd"]), min(item[4][sid] for item in brute))
                self.assertEqual(direct(book, witness["minimum_80"]["filled_signed"], price)[3],
                                 Fraction(summary["worst80_usd"]))
                self.assertEqual(direct(book, witness["minimum_10"]["filled_signed"], price)[4][summary["worst10_security_id"]],
                                 Fraction(summary["worst10_usd"]))
                self.assertGreaterEqual(Fraction(summary["full10_usd"]), 0)
                self.assertLess(Fraction(summary["worst10_usd"]), 0)

    def test_full_execution_can_hide_total_equity_violation(self):
        book = Account("TEST", run.SIGNAL, Fraction(205), Fraction(), Fraction(), {
            "A": Holding(53, Fraction(15), True), "B": Holding(0, Fraction(15), True),
        })
        for row, _, witness in analyze_book(book, {"A": -1, "B": 1}):
            self.assertGreaterEqual(Fraction(row["full80_usd"]), 0)
            self.assertLess(Fraction(row["worst80_usd"]), 0)
            self.assertEqual(witness["minimum_80"]["filled_signed"], {"A": 0, "B": 1})
            self.assertFalse(row["holds80_all"])

    def test_limit_reserve_uses_settled_cash_without_receivables(self):
        book = replace(small_account(), settled=Fraction(), unsettled=Fraction(900))
        changes = {"A": -2, "B": 1, "ZERO": 0}
        expected = Fraction("31.5") * (1 + FEE)
        for row, _, _ in analyze_book(book, changes):
            self.assertEqual(Fraction(row["reserve_usd"]), expected)
            self.assertEqual(Fraction(row["unused_usd"]), -expected)
            self.assertEqual(row["cash_status"], "STOP")
        for row, _, _ in analyze_book(replace(book, settled=expected), changes):
            self.assertEqual(row["unused_usd"], "0")
            self.assertEqual(row["cash_status"], "PASS")

    def test_zero_package_and_exact_cap(self):
        book = Account("TEST", run.SIGNAL, Fraction(20), Fraction(), Fraction(), {
            "A": Holding(8, Fraction(10), True), "ZERO": Holding(0, Fraction(1), True),
        })
        for row, issues, witness in analyze_book(book, {"A": 0, "ZERO": 0}):
            self.assertEqual((row["full80_usd"], row["worst80_usd"], row["reserve_usd"]), ("0", "0", "0"))
            self.assertTrue(row["holds80_all"])
            self.assertEqual(witness["minimum_80"]["filled_signed"], {"A": 0, "ZERO": 0})
            self.assertEqual(len(issues), 2)


class PublishedChecks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        hashes = run.verify_manifest(ROOT)
        cls.trial = csv_rows(run.pinned(ROOT, run.TRIAL, hashes))

    def test_normal_entry_accepts_any_row_order_and_other_complete_packages(self):
        published = csv_rows((HERE / "output/summary.csv").read_bytes())
        evaluated = run.evaluate(ROOT, list(reversed(self.trial)))
        converted = [{key: "" if value is None else str(value) for key, value in row.items()} for row in evaluated]
        self.assertEqual(converted, published)
        changed = [dict(row) for row in self.trial]
        first = next(row for row in changed if row["model"] == "H" and row["cash_limited_signed"] == "1")
        first["cash_limited_signed"] = "0"
        updated = run.evaluate(ROOT, changed)
        for before, after in zip(evaluated, updated, strict=True):
            with self.subTest(model=before["model"], price=before["price"]):
                if before["model"] == "H":
                    self.assertLess(Fraction(after["reserve_usd"]), Fraction(before["reserve_usd"]))
                else:
                    self.assertEqual(before, after)

    def test_invalid_packages_refuse_explicitly_including_missing_zero(self):
        original = self.trial
        buy = next(i for i, row in enumerate(original) if row["cash_limited_signed"] == "1")
        exit_i = next(i for i, row in enumerate(original) if int(row["cash_limited_signed"]) < 0)
        zero = next(i for i, row in enumerate(original) if row["cash_limited_signed"] == "0")

        def changed(i, **fields):
            return [*original[:i], dict(original[i], **fields), *original[i + 1:]]

        cases = (
            ("duplicate", [*original, original[0]], "STOP"),
            ("alien", changed(0, signal="2020-02-27"), "STOP"),
            ("missing_zero", [*original[:zero], *original[zero + 1:]], "UNKNOWN"),
            ("short", changed(buy, cash_limited_signed="-1"), "STOP"),
            ("exit_remainder", changed(exit_i, cash_limited_signed="0"), "STOP"),
            ("fractional", changed(buy, cash_limited_signed="1/2"), "STOP"),
        )
        for name, package, status in cases:
            with self.subTest(case=name):
                with self.assertRaises(Refusal) as failure:
                    run.evaluate(ROOT, package)
                self.assertEqual(failure.exception.status, status)

    def test_witnesses_attain_published_bounds_on_all_books(self):
        books = run.accounts(ROOT)
        issues = csv_rows((HERE / "output/issues.csv").read_bytes())
        self.assertEqual(len(issues), 118)
        index = run.index(self.trial, *run.KEY)
        witnesses = json.loads((HERE / "output/witnesses.json").read_bytes())
        summaries = run.index(csv_rows((HERE / "output/summary.csv").read_bytes()), "model", "price")
        self.assertEqual(len(witnesses), 6)
        for proof in witnesses:
            model, price, signal = proof["model"], proof["price"], proof["signal"]
            full = {sid: int(index[model, signal, sid]["cash_limited_signed"]) for sid in books[model].holdings}
            row = summaries[model, price]
            full_cash = direct(books[model], full, price)
            self.assertEqual(Fraction(row["full_nav_usd"]), full_cash[0])
            self.assertEqual(Fraction(row["full_settled_usd"]), full_cash[1])
            self.assertEqual(Fraction(row["full_unsettled_usd"]), full_cash[2])
            for metric in ("minimum_80", "minimum_10"):
                attained = proof[metric]
                fills = attained["filled_signed"]
                self.assertEqual(fills.keys(), full.keys())
                for sid, qty in fills.items():
                    self.assertLessEqual(min(0, full[sid]), qty)
                    self.assertLessEqual(qty, max(0, full[sid]))
                value = direct(books[model], fills, price)
                expected = value[3] if metric == "minimum_80" else value[4][attained["security_id"]]
                self.assertEqual(Fraction(attained["slack_usd"]), expected)
                self.assertEqual(Fraction(row["worst80_usd" if metric == "minimum_80" else "worst10_usd"]), expected)

    def test_reports_keep_test_scope_and_stops(self):
        output = HERE / "output"
        report = json.loads((output / "report.json").read_bytes())
        self.assertEqual((report["scope"], report["new_searches"], report["new_trades"], report["annual"]),
                         ("TRIAL_ONLY", 0, 0, "NOT_RUN"))
        self.assertEqual(report["source_limits"]["FE_queue"], "STOP")
        self.assertEqual(report["source_limits"]["actual_market_execution"], "UNKNOWN")
        self.assertEqual(json.loads((output / "counterexample.json").read_bytes()), run.counterexample())


if __name__ == "__main__":
    unittest.main(verbosity=2)
