import copy
import csv
import gzip
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import audit
import records
import run
import show


REPO = Path(__file__).resolve().parents[5]
SHARED = REPO / run.TASK / "shared"
TARGET = ("H", "1", 32)
PREVIOUS = ("H", "1", 31)


def save_slice(root, header, rows, path, future=False):
    opener = gzip.open if path.endswith(".gz") else open
    with opener(root / path, "wt", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=header, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
        if future:
            file.write('H,1,33,"invalid future record')


class StepTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        wanted = {TARGET, PREVIOUS}
        cls.ledgers = dict(records.rows(SHARED / "ledger.csv", records.LEDGER_FIELDS, audit, wanted))
        cls.orders = {key: [] for key in wanted}
        for key, row in records.rows(SHARED / "orders.csv.gz", records.ORDER_FIELDS, audit, wanted):
            cls.orders[key].append(row)
        cls.view = records.read_step(SHARED, TARGET, audit)

    def rejected(self, expected, function, *args):
        with self.assertRaises(ValueError) as error:
            function(*args)
        self.assertEqual(str(error.exception), expected)

    def test_exact_focal_cash_sales_rights_and_next_balance(self):
        plan, result = self.view["plan"], self.view["result"]
        self.assertEqual((plan["required"], plan["conditional_reserve"], plan["opening"]),
                         (["T061"], 66_609_896_976, 76_879_496_101))
        self.assertEqual((result["gate"], result["confirmed"], result["reserve"], result["paid"]),
                         ("SALE_FAILED", [], 0, 0))
        self.assertEqual((result["cash"], result["sales"], result["earned"], result["claims"]),
                         (76_879_496_101, 9_117_264_000, 25_850_000, 9_143_114_000))
        self.assertEqual((result["stock"], result["nav_after"]), (18_104_130_000, 104_126_740_101))
        self.assertEqual(self.view["next"], dict(step=33, opening=86_022_610_101, nav=104_126_740_101,
                         positions={"T061": {"quantity": 235, "mark": 3951}, "T063": {"quantity": 216, "mark": 4083}}))
        lines = {row["key"]: row for row in result["issues"]}
        self.assertEqual((lines["T061"]["price"], lines["T061"]["filled"]), (4628, 0))
        self.assertEqual((lines["T062"]["price"], lines["T062"]["filled"]), (4000, -228))
        self.assertEqual((lines["T064"]["price"], lines["T064"]["sent"], lines["T064"]["status"]),
                         (None, 0, "SALE_FAILED"))

    def test_plan_is_constructed_with_post_fields_removed(self):
        summary = {k: v for k, v in self.ledgers[TARGET].items() if k not in
                   {"gate", "confirmed", "reserve", "paid", "sales", "fee", "claims", "earned", "nav_after"}}
        orders = [{k: v for k, v in row.items() if k not in
                   {"sent", "price", "filled", "after", "close", "units", "dividend", "sale"}}
                  for row in self.orders[TARGET]]
        result = audit.plan_view(summary, orders)
        expected = {k: v for k, v in self.view["plan"].items() if k not in {"cash_before_release", "released_claims"}}
        self.assertEqual(result, expected)
        self.assertTrue(all("price" not in row for row in result["positions"]))

    def test_view_survives_absent_or_malformed_future_body(self):
        for future in (False, True):
            with self.subTest(future=future), tempfile.TemporaryDirectory() as temp:
                root = Path(temp)
                save_slice(root, records.LEDGER_FIELDS, [self.ledgers[PREVIOUS], self.ledgers[TARGET]], "ledger.csv", future)
                save_slice(root, records.ORDER_FIELDS, self.orders[PREVIOUS] + self.orders[TARGET], "orders.csv.gz", future)
                self.assertEqual(records.read_step(root, TARGET, audit), self.view)

    def test_bounded_reader_stops_after_next_header_key(self):
        known = "H,1,32,known body\n"
        boundary = "H,1,33,"
        stream = io.StringIO(known + boundary + "sensitive outcome fields")
        records_read = list(records._bounded(stream, (0, 1, 32), audit, "test"))
        self.assertEqual(records_read, [(TARGET, known)])
        self.assertEqual(stream.tell(), len(known + boundary))

    def test_extra_and_missing_order_rows_are_rejected(self):
        rows = self.orders[TARGET]
        self.rejected("STOP H/1/32/T061/duplicate", audit.plan_view, self.ledgers[TARGET], [*rows, rows[0]])
        self.rejected("UNKNOWN H/1/32/selected_count", audit.plan_view, self.ledgers[TARGET],
                      [row for row in rows if row["key"] != "T064"])
        self.rejected("STOP H/1/32/T100/row_membership", audit.plan_view, self.ledgers[TARGET],
                      [*rows, {**rows[-1], "key": "T100", "active": "0", "selected": "0", "target": "0"}])

    def test_corrupted_amount_wrong_sign_and_missing_price(self):
        ledger = self.ledgers[TARGET]
        orders = self.orders[TARGET]
        for issue, field, value, message in (
            ("T061", "dividend", "25850001", "STOP H/1/32/T061/dividend"),
            ("T062", "filled", "228", "STOP H/1/32/T062/filled"),
            ("T062", "sale", "9117264001", "STOP H/1/32/T062/sale"),
            ("T062", "price", "", "UNKNOWN H/1/32/T062/price"),
            ("T064", "price", "4130", "STOP H/1/32/T064/price"),
        ):
            with self.subTest(field=field, issue=issue):
                current = [{**row, field: value} if row["key"] == issue else row for row in orders]
                self.rejected(message, audit.audit_transition, ledger, current)
        self.rejected("STOP H/1/32/revaluation", audit.audit_transition,
                      {**ledger, "revaluation": "-1561659999"}, orders)

    def test_prior_positions_not_replaced_by_a_nav_match(self):
        previous = audit.audit_transition(self.ledgers[PREVIOUS], self.orders[PREVIOUS])
        edited = copy.deepcopy(previous)
        edited["positions"]["T061"]["quantity"] -= 1
        self.rejected("STOP H/1/32/link/T061", audit.check_link, self.view["plan"], edited)
        self.rejected("UNKNOWN H/1/32/link", audit.check_link, self.view["plan"], None)

    def test_terminal_and_no_post_end_settlement(self):
        terminal = records.read_step(SHARED, ("H", "1", 599), audit)
        self.assertIsNone(terminal["next"])
        self.assertEqual((terminal["result"]["cash"], terminal["result"]["claims"], terminal["result"]["nav_after"]),
                         (56_746_504_414, 29_309_567_594, 146_540_062_008))
        self.assertIn("КОНЕЦ ПУТИ", show.render(terminal))
        self.assertNotIn("К СИГНАЛУ 600", show.render(terminal))

    def test_cli_json_and_human_views_from_root(self):
        script = REPO / run.TASK / "results/sol_2/show.py"
        command = [sys.executable, "-I", "-B", str(script), "--model", "H", "--budget", "1", "--step", "32"]
        raw = subprocess.check_output([*command, "--json"], cwd=REPO, text=True)
        self.assertEqual(json.loads(raw), self.view)
        text = subprocess.check_output(command, cwd=REPO, text=True)
        self.assertLess(text.index("ДО СДЕЛКИ"), text.index("ПОСЛЕ СДЕЛКИ"))
        self.assertIn("86 022,610101 USD", text)
        self.assertIn("T061", text)


class ChainTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tables, cls.summary, cls.views = run.calculate(REPO)

    def test_all_links_stocks_and_requirements_reconcile(self):
        self.assertEqual(self.summary["checks"], dict(chains=12, steps=7200, links=7188, issue_rows=73579,
                         gates={"ADMITTED": 4509, "NO_GUARANTEE": 1744, "SALE_FAILED": 947}, technical_stops=0))
        self.assertEqual(len(self.tables["accounts"]), 12)
        for row in self.tables["accounts"]:
            self.assertEqual((row["steps"], row["initial_nav"], row["links"]), (600, 100_000_000_000, 599))
            self.assertEqual(row["final_nav"], row["final_cash"] + row["final_claims"] + row["final_stock"])
        self.assertEqual(sum(row["final_claims"] > 0 for row in self.tables["accounts"]), 11)

    def test_comparisons_and_nonempty_witness_are_exact(self):
        rows = self.tables["comparisons"]
        self.assertEqual(len(rows), 9)
        totals = {field: sum(row[field] for row in rows) for field in ("compared_steps", "same_quantities",
                  "same_quantities_different_cash", "same_nonempty_quantities_different_cash", "same_cash",
                  "same_cash_different_claims", "same_opening", "same_opening_different_claims", "terminal_same_quantities")}
        self.assertEqual(totals, dict(compared_steps=5400, same_quantities=194, same_quantities_different_cash=152,
                         same_nonempty_quantities_different_cash=144, same_cash=42, same_cash_different_claims=0,
                         same_opening=51, same_opening_different_claims=0, terminal_same_quantities=0))
        row = next(r for r in self.tables["comparison_examples"] if r["case"] == "same_nonempty_quantities_different_cash")
        self.assertEqual((row["model"], row["left_budget"], row["right_budget"], row["step"]), ("M", "2", "ALL", 314))
        self.assertEqual(row["left_stock"], row["right_stock"])
        self.assertEqual((row["left_cash"] - row["right_cash"], row["left_claims"] - row["right_claims"]),
                         (16_626_003, 21_413_574))

    def test_examples_separate_guarantee_and_actual_permission(self):
        stopped, admitted, empty = (self.views[key] for key in ("no_guarantee", "admitted", "admitted_empty"))
        self.assertEqual((stopped["plan"]["action"], stopped["result"]["gate"], stopped["result"]["reserve"]),
                         ("STOP", "NO_GUARANTEE", 0))
        self.assertGreater(stopped["result"]["sales"], 0)
        self.assertTrue(admitted["result"]["confirmed"])
        self.assertGreater(admitted["result"]["reserve"], 0)
        self.assertEqual((empty["result"]["gate"], empty["result"]["reserve"]), ("ADMITTED", 0))

    def test_output_header_and_stated_limits_of_use(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            run.build(REPO, path)
            with (path / "accounts.csv").open(newline="", encoding="utf-8") as file:
                reader = csv.reader(file)
                self.assertEqual(next(reader), ["model", "budget", "steps", "initial_nav", "final_nav",
                                                "final_cash", "final_claims", "final_stock", "links"])
                self.assertEqual(sum(1 for _ in reader), 12)
            summary = json.loads((path / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual((summary["market_admission"], summary["market_result"], summary["market_years_completed"]),
                             ("STOP", "UNKNOWN", 0))
