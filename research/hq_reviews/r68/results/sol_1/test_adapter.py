import copy
import json
import sys
import tempfile
import unittest
from fractions import Fraction as F
from pathlib import Path

ROLE = Path(__file__).resolve().parent
sys.path.insert(0, str(ROLE))

from adapter import Defect, audit, classify_order, summarize_batch
from metrics import concentration, drawdown_series, nominal_lower_bound, turnover_path
from run import calculate, read_data, verify_inputs, write_results


ROOT = ROLE.parents[4]


class SharedInputsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = read_data(ROOT)
        cls.receipt, cls.tables = calculate(ROOT)

    def test_locked_totals_and_spread(self):
        self.assertEqual(len(verify_inputs(ROOT)), 16)
        self.assertEqual(self.receipt["status"], "OK")
        self.assertEqual(self.receipt["r67_totals"], "MATCH")
        self.assertEqual((self.receipt["filled_orders"], self.receipt["refusals"]), (409, 22))
        batches = self.tables["batches"]
        self.assertEqual(len(batches), 36)
        self.assertTrue(all(row["nav_before_from_after_micro"] == row["nav_before_from_incoming_micro"] for row in batches))
        self.assertEqual(sum(row["filled"] + row["refused"] for row in batches), 431)
        b, m = (sum((F(row["turnover_micro"], row["nav_after_micro"] + row["fee_micro"])
                     for row in batches if row["model"] == book), F(0)) for book in ("B", "M"))
        row = self.tables["limits"][0]
        self.assertEqual(row["turnover_gap_pp"], 100 * (b - m))
        self.assertEqual(row["minimum_reduction_nominal_cents"], 19_288_058)
        self.assertEqual((row["first_crossing"], row["returns_within_cumulative_limit"]), ("2020-05-01", ""))
        self.assertEqual((row["turnover_status"], row["drawdown_status"], row["annual_es_status"]),
                         ("FAIL", "PASS", "UNKNOWN"))

    def test_input_order_does_not_change_results(self):
        reversed_data = {name: list(reversed(rows)) for name, rows in self.data.items()}
        self.assertEqual(audit(reversed_data), audit(self.data))

    def test_incomplete_mark_is_unknown(self):
        variant = copy.deepcopy(self.data)
        target = next(row for row in variant["lots"] if row["prior"] != "0")
        target["close_cents"] = ""
        result = audit(variant)
        self.assertEqual(result["status"], "UNKNOWN")
        self.assertTrue(result["issues"][0]["key"].endswith("/close_cents"))
        self.assertFalse(result["batches"])

    def test_missing_order_and_wrong_fee_stop(self):
        variant = copy.deepcopy(self.data)
        target = variant["orders"].pop(0)
        self.assertNotEqual(target["filled"], "0")
        self.assertEqual(audit(variant)["status"], "STOP")
        target["fee_micro"] = str(int(target["fee_micro"]) + 1)
        variant["orders"].append(target)
        result = audit(variant)
        self.assertEqual(result["status"], "STOP")
        self.assertTrue(result["issues"][0]["key"].endswith("/fee_micro"))

    def test_first_and_between_counts(self):
        by_phase = {(row["model"], row["phase"]): row for row in self.tables["concentration"]}
        self.assertEqual(by_phase["H", "EXECUTION"]["stock_exceeded_closes"], 1)
        self.assertEqual(by_phase["H", "BETWEEN"]["stock_exceeded_closes"], 42)
        for model in ("H", "B", "M"):
            self.assertEqual([by_phase[model, phase]["closes"] for phase in ("EXECUTION", "BETWEEN")], [12, 240])
        m = max((row for row in self.tables["breach_episodes"] if row["model"] == "M" and row["metric"] == "ANY_ISSUE_10"),
                key=lambda row: row["sessions"])
        self.assertEqual((m["sessions"], m["open_at_end"], m["returned_date"]), (41, True, None))


class ArithmeticTests(unittest.TestCase):
    def test_settlement_and_payment_are_transfers(self):
        before = dict(cash_micro=15_000_000_000, pending_micro=500_000_000, rights_micro=60_000_000)
        after = dict(cash_micro=12_539_100_000, pending_micro=3_998_800_000, rights_micro=50_000_000,
                     nav_micro=25_587_900_000, turnover_micro=7_000_000_000, cost_micro=2_100_000)
        rows = [
            dict(filled=1, gross_micro=3_000_000_000, fee_micro=900_000, reserve_micro=3_000_900_000, category="entry"),
            dict(filled=-1, gross_micro=4_000_000_000, fee_micro=1_200_000, reserve_micro=0, category="required_exit"),
        ]
        batch = dict(signal="2020-01-02", execution="2020-01-03", reserve_micro="3000900000", lines="2")
        signal = dict(nav_micro=25_000_000_000, cash_micro=15_000_000_000)
        result = summarize_batch("B", batch, rows, before, after, 10_000_000_000, 30_000_000, 24_000_000_000, signal)
        self.assertEqual(result["nav_before_from_after_micro"], 25_590_000_000)
        self.assertEqual(result["nav_before_from_incoming_micro"], 25_590_000_000)
        self.assertEqual(result["turnover_s01"], F(700, 2559))
        self.assertEqual(result["turnover_from_signal"], F(7, 25))
        self.assertEqual(result["turnover_from_initial"], F(7, 24))

    def test_exit_classes_are_disjoint(self):
        quantities = ((0, 3, False), (1, 3, False), (4, -3, False), (3, -3, False), (3, -3, True), (3, 0, True))
        self.assertEqual([classify_order(*item) for item in quantities],
                         ["entry", "increase", "reduce", "full_exit", "required_exit", "refused"])

    def test_cumulative_return_includes_equality(self):
        b_values = [F(3, 10), F(0), F(1, 50), F(0)]
        m_values = [F(0), F(1, 20), F(0), F(1, 50)]
        rows = [
            dict(model=book, signal=str(i), execution=str(i + 1), turnover_micro=0,
                 turnover_s01=value, turnover_from_signal=value, turnover_from_initial=value)
            for book, values in (("B", b_values), ("M", m_values)) for i, value in enumerate(values)
        ]
        path = turnover_path(rows, "B", "M")
        self.assertEqual([row["event"] for row in path], ["CROSS_UP", "RETURN", "CROSS_UP", "RETURN"])
        self.assertEqual([row["cumulative_s01_pp"] for row in path], [30, 25, 27, 25])

    def test_smallest_denominator_then_capacity(self):
        rows = [
            dict(signal="1", execution="2", nav_before_from_after_micro=200, turnover_s01=F(1, 4)),
            dict(signal="2", execution="3", nav_before_from_after_micro=100, turnover_s01=F(1, 10)),
        ]
        nominal, parts = nominal_lower_bound(rows, F(1, 5))
        self.assertEqual(nominal, 30)
        self.assertEqual([row["removed_nominal_micro"] for row in parts], [10, 20])
        with self.assertRaises(Defect):
            nominal_lower_bound(rows, F(2, 5))

    def test_relative_peak_and_breach_episodes(self):
        navs = [100, 110, 110, 99, 112]
        phases = ["INITIAL", "EXECUTION", "BETWEEN", "BETWEEN", "BETWEEN"]
        stocks = [F(0), F(4, 5), F(81, 100), F(81, 100), F(4, 5)]
        weights = [F(0), F(1, 10), F(11, 100), F(11, 100), F(1, 10)]
        rows = [dict(model="B", date=str(i), nav_micro=nav, phase=phase, stock_share=stock,
                     issue_shares={"TEST": weight} if weight else {})
                for i, (nav, phase, stock, weight) in enumerate(zip(navs, phases, stocks, weights, strict=True))]
        daily = drawdown_series(rows)
        self.assertEqual((daily[3]["drawdown_pp"], daily[3]["peak_date"]), (10, "2"))
        phase, _, events, _ = concentration(rows, daily)
        self.assertEqual((phase[1]["stock_exceeded_closes"], phase[1]["any_issue_exceeded_closes"]), (0, 0))
        self.assertEqual((phase[2]["stock_exceeded_closes"], phase[2]["any_issue_exceeded_closes"]), (2, 2))
        self.assertEqual({(item["sessions"], item["returned_date"], item["open_at_end"]) for item in events},
                         {(2, "4", False)})


class CustodyTests(unittest.TestCase):
    def test_missing_and_changed_hash_are_distinct(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            receipt, tables = calculate(root)
            self.assertEqual(receipt["status"], "UNKNOWN")
            output = root / "output"
            write_results(output, receipt, tables)
            self.assertEqual({item.name for item in output.iterdir()}, {"receipt.json", "section.md"})
            self.assertEqual(json.loads((output / "receipt.json").read_text())["status"], "UNKNOWN")
            bad = root / receipt["issues"][0]["key"]
            bad.parent.mkdir(parents=True)
            bad.write_text("changed\n")
            receipt, tables = calculate(root)
            self.assertEqual(receipt["status"], "STOP")
            self.assertFalse(tables)


if __name__ == "__main__":
    unittest.main()
