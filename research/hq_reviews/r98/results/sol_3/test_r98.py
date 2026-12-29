"""Авторские проверки платежной границы, остатков и смены статусов"""

import csv
import json
import re
import unittest
from collections import defaultdict
from fractions import Fraction
from pathlib import Path
from tempfile import TemporaryDirectory

from r98_cash import _obstacle, _scope, analyze_book, gate, settlement
from run import BASE, digest_findings, main, read_tables


ROOT = Path(__file__).resolve().parents[5]


class CashTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tables, cls.versions = read_tables(ROOT)
        cls.tables = tables
        cls.days, cls.signals, cls.traces, cls.metrics = [], [], [], []
        for book, rows in tables["days"].items():
            key = dict(zip(("year", "model"), book, strict=True))
            domain, = tables["domain"][book]
            domain = {**domain, "last_bp": Fraction(domain["last_bp"])}
            a, b, c, d = analyze_book(key, sorted(rows, key=lambda a: a["date"]),
                                     sorted(tables["packets"][book], key=lambda a: a["month"]),
                                     {(r["month"], r["bp"]): r for r in tables["controls"][book]},
                                     domain, tables["years"][book][0])
            for output, value in zip((cls.days, cls.signals, cls.traces, cls.metrics), (a, b, c, d), strict=True):
                output.extend(value)
        cls.facts = digest_findings(cls.days, cls.signals, cls.metrics, cls.traces)

    def test_population_and_prepared_evidence(self):
        f = self.facts
        self.assertEqual(len(self.versions), 5)
        self.assertEqual((f["cash_day_rows"], f["signal_rows"], f["book_rate_rows"]), (18240, 864, 72))
        self.assertEqual((f["traced_sales"], f["packets_without_recorded_sales"]), (99, 9))
        self.assertEqual((f["submitted_orders"], f["unknown_execution_orders"]), (1412, 25))
        self.assertEqual(f["signals_with_different_archived_cash"], 0)

    def test_exact_flows_at_every_close_and_no_new_income_at_transfer(self):
        past = defaultdict(lambda: (0, 0, 0))
        for d in self.days:
            key = d["year"], d["model"], d["bp"]
            self.assertEqual(d["cash_loss_micro"], d["buy_extra_micro"] + d["cleared_loss_micro"])
            self.assertEqual(d["nav_loss_micro"], d["cash_loss_micro"] + d["pending_loss_micro"])
            transfer = d["day_transfer_to_cash_micro"]
            buy, sale = d["day_buy_extra_micro"], d["day_sell_extra_micro"]
            nav, cash, pending = past[key]
            self.assertEqual(d["nav_loss_micro"] - nav, buy + sale)
            self.assertEqual(d["cash_loss_micro"] - cash, buy + transfer)
            self.assertEqual(d["pending_loss_micro"] - pending, sale - transfer)
            self.assertEqual(d["rights_delta_micro"], 0)
            past[key] = (d["nav_loss_micro"], d["cash_loss_micro"], d["pending_loss_micro"])

    def test_peaks_keep_before_and_diagnostic_examples_separate(self):
        p = self.facts["peaks"]
        self.assertEqual(self.facts["premature_book_days"], 297)
        self.assertEqual(self.facts["premature_day_rate_rows"], 2079)
        self.assertEqual(self.facts["premature_before_obstacle_rows"], 594)
        self.assertEqual((p["all"]["bp"], p["all"]["pending_loss_micro"], p["all"]["scope"]),
                         (200, 1_339_438_048, "AFTER"))
        self.assertEqual((p["before_obstacle"]["pending_loss_micro"], p["before_obstacle"]["scope"]),
                         (397_740_642, "BEFORE"))
        for peak, clearance in (("all", "all_clearance_close"), ("before_obstacle", "before_clearance_close")):
            self.assertEqual(p[peak]["nav_loss_micro"], p[clearance]["nav_loss_micro"])
            self.assertEqual(p[peak]["pending_loss_micro"], p[clearance]["day_transfer_to_cash_micro"])

    def test_signal_errors_are_independent_scenarios(self):
        f = self.facts
        self.assertEqual(f["false_pass"]["ignore_sales"],
                         {"total": 48, "before": 0, "at": 8, "after": 40, "delayed_first_obstacles": 8})
        self.assertEqual(f["false_pass"]["spend_rights"],
                         {"total": 14, "before": 0, "at": 9, "after": 5, "delayed_first_obstacles": 9})
        self.assertEqual(f["both_errors_false_pass"], 11)
        h = f["signal_witnesses"]["both_errors"]
        self.assertEqual((h["signal"], h["model"], h["bp"]), ("2019-03-29", "B", 10))
        self.assertEqual((h["slack_micro"], h["ignore_sales_micro"], h["spend_rights_micro"]),
                         (-72_830_549, 15_432_964, 47_606_951))
        for a in self.signals:
            self.assertEqual(a["slack_micro"] + a["prior_cleared_loss_micro"], a["ignore_sales_micro"])
            self.assertEqual(a["slack_micro"] + a["rights_micro"], a["spend_rights_micro"])
            self.assertEqual(a["mechanical_only"], int(a["scope"] != "BEFORE"))

    def test_zero_boundary_and_both_causes_on_same_date(self):
        self.assertEqual((gate(0), gate(-1), gate(None)), ("PASS", "FAIL", "UNKNOWN"))
        first, reason = _obstacle([
            {"cash_status": "PASS", "signal": "2021-01-29", "limit_status": "FAIL", "execution": "2021-02-01"},
            {"cash_status": "UNKNOWN", "signal": "2021-02-01", "limit_status": "PASS", "execution": "2021-02-02"},
        ], "cash_status")
        self.assertEqual((first, reason), ("2021-02-01", "CASH_UNKNOWN|LIMIT_FAIL"))
        self.assertEqual([_scope(d, first) for d in ("2021-01-29", "2021-02-01", "2021-02-02")],
                         ["BEFORE", "AT", "AFTER"])

    def test_unreconciled_sales_and_missing_sale_stay_distinct(self):
        p = {"execution": "2021-02-01", "sell_micro": 10_000, "sale_status": "CLEARED", "first_zero": "2021-02-03"}
        sales = [{"date": f"2021-02-0{i}", "sales_micro": n} for i, n in enumerate((9997, 9997, 0), 1)]
        self.assertEqual(settlement(p, sales), ("CLEARED", "2021-02-03", 9997, ""))
        self.assertEqual(settlement(p, [sales[0], {**sales[1], "sales_micro": 0}, sales[2]])[0], "UNKNOWN")
        self.assertEqual(settlement(p, [sales[0], {**sales[1], "sales_micro": 9996}, sales[2]])[0], "UNKNOWN")
        no_sale = {**p, "sell_micro": 0, "sale_status": "NO_RECORDED_SALE", "first_zero": ""}
        self.assertEqual(settlement(no_sale, [sales[2]])[0], "NO_RECORDED_SALE")
        self.assertEqual(settlement(no_sale, sales)[0], "UNKNOWN")

    def test_publishable_outputs_repeat_and_keep_contract_fields(self):
        with TemporaryDirectory() as name:
            first, second = (Path(name) / d for d in ("first", "second"))
            for out in (first, second):
                self.assertEqual(main(ROOT, out), 0)
            self.assertEqual({f.name for f in first.iterdir()}, {f.name for f in second.iterdir()})
            for f in first.iterdir():
                self.assertEqual(f.read_bytes(), (second / f.name).read_bytes())
            with (first / "cash_days.csv").open(newline="", encoding="utf-8") as file:
                reader = csv.reader(file)
                self.assertEqual(next(reader)[:9], ["year","model","date","bp","buy_extra_micro","cleared_loss_micro",
                                                    "pending_loss_micro","cash_loss_micro","nav_loss_micro"])
            with (first / "signals.csv").open(newline="", encoding="utf-8") as file:
                self.assertEqual(next(csv.reader(file))[:7], ["year","model","month","bp","slack_micro",
                                                          "ignore_sales_micro","spend_rights_micro"])
            summary = json.loads((first / "summary.json").read_text())
            self.assertEqual((summary["status"], summary["base_commit"]), ("OK", BASE))
            self.assertEqual(summary["scope_status"]["actual_spendable_cash"], "UNKNOWN")
            for link in re.findall(r"\[[^]]+\]\(([^)]+)\)", (first / "section.md").read_text()):
                self.assertTrue((first / link).is_file(), link)
