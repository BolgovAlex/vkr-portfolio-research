import csv
import shutil
import sys
import tempfile
import unittest
from decimal import Decimal, localcontext
from fractions import Fraction
from pathlib import Path
from xml.etree import ElementTree


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import adapter
import attribution
import presentation
import run


ROOT = Path(__file__).resolve().parents[5]
HQ = ROOT / "research/hq_reviews"
ANALYSIS = HQ / "r65/analysis"
FIXED = HQ / "r63/fixed"
MARCH_RIGHT = "events/2020-03-13/CUSIP.233331107"


class Arithmetic(unittest.TestCase):
    def test_income_at_execution_belongs_to_old_quantity(self):
        amounts = adapter.asset_parts(5, 9, 9 - 5, 4, adapter.Amount(200), adapter.Amount(300),
                                      adapter.Amount(450), adapter.Amount(11), adapter.Amount(17), 3)
        self.assertEqual(amounts["initial"].value, (450 - 200 + 11 + 17) * 5)
        self.assertEqual(amounts["target"].value, (450 - 300 + 17) * 4)
        self.assertEqual(amounts["new_actual"].value, amounts["target"].value)
        self.assertEqual(amounts["fee_effect"].value, -3)

    def test_cut_and_refusal_use_signed_changes(self):
        amounts = adapter.asset_parts(3, 10, 5, 2, adapter.Amount(100), adapter.Amount(200),
                                      adapter.Amount(300), adapter.Amount(), adapter.Amount(10), 1)
        self.assertEqual(tuple(amounts[name].value for name in adapter.PARTS), (630, 770, -220, -330, -1))
        self.assertEqual(adapter.total(amounts[p] for p in adapter.PARTS).value, 849)

    def test_unknown_price_and_rate_times_zero(self):
        empty = adapter.Amount()
        amounts = adapter.asset_parts(0, 0, 0, 0, empty, adapter.unknown_micros("execution"),
                                      adapter.unknown_micros("end"), empty, adapter.unknown_micros("rate"), 0)
        self.assertTrue(all(x.value == 0 for x in amounts.values()))

    def test_unknown_rate_cancels_only_after_full_sale(self):
        common = (adapter.Amount(100), adapter.Amount(200), adapter.Amount(300),
                  adapter.Amount(10), adapter.unknown_micros("rate"), 0)
        sold = adapter.asset_parts(5, 0, -5, -5, *common)
        self.assertIsNone(sold["initial"].value)
        self.assertIsNone(sold["target"].value)
        self.assertEqual((sold["initial"] + sold["target"]).value, 550)
        self.assertEqual(sold["old_actual"].value, 550)
        partial = adapter.asset_parts(5, 2, -3, -3, *common)
        still_open = adapter.total(partial[k] for k in adapter.PARTS)
        self.assertIsNone(still_open.value)
        self.assertEqual(dict(still_open.terms), {"rate": 2})

    def test_equal_factors_use_derivative_with_nonzero_components(self):
        factor = attribution.secant(Fraction(11, 10), Fraction(11, 10))
        self.assertEqual(factor, Decimal(10_000) / Decimal("1.1"))
        a = attribution.compare_amount(adapter.Amount(10), adapter.Amount(5), 100, 200, factor)
        b = attribution.compare_amount(adapter.Amount(0), adapter.Amount(15), 100, 200, factor)
        self.assertGreater(a.known, 0)
        self.assertEqual((a + b).value, 0)
        self.assertEqual(attribution.log_gap(Fraction(11, 10), Fraction(11, 10)), 0)
        with self.assertRaises(ValueError):
            attribution.secant(Fraction(0), Fraction(1))


class FixedStudy(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = adapter.analyze(ANALYSIS, FIXED)
        cls.numbers = attribution.complete_pairs(cls.result)
        cls.by_month = {(x["pair"], x["end"]): x for x in cls.numbers["monthly"]}
        cls.by_account = {(x["model"], x["signal"]): x for x in cls.result["rows"]}

    def test_12_balances_close_to_microdollar(self):
        self.assertEqual(self.result["status"], "UNKNOWN")
        self.assertEqual((len(self.result["rows"]), len(self.result["assets"])), (12, 224))
        self.assertTrue(all(row["net_micro"] == row["observed_net_micro"] for row in self.result["rows"]))
        self.assertEqual([sum(row["transitions"] for row in self.result["rows"] if row["model"] == book)
                          for book in adapter.BOOKS], [83, 83, 83])
        for book in adapter.BOOKS:
            row = self.by_account[book, "2019-12-31"]
            self.assertEqual((row["nav_initial_micro"], row["initial_micro"]), (100_000_000_000, 0))

    def test_published_key_coverage_keeps_refusals(self):
        self.assertEqual(sum(bool(x["order"]) for x in self.result["assets"]), 142)
        self.assertEqual(sum(bool(x["fill"]) for x in self.result["assets"]), 122)
        before = adapter.indexed(ANALYSIS / "before.csv", "model", "signal", "security_id")
        self.assertEqual({(r["model"], r["signal"], r["security_id"]) for r in self.result["assets"]}, before.keys())

    def test_march_unknown_is_local_to_two_members(self):
        for book, quantity in (("B", 29), ("H", 17), ("M", 17)):
            row = self.by_account[book, "2020-02-28"]
            self.assertEqual(row["unresolved"], {"initial": {MARCH_RIGHT: quantity}, "target": {MARCH_RIGHT: -quantity}})
            self.assertIsNotNone(row["coupled_micro"])
            self.assertTrue(all(row[f"{p}_micro"] is not None for p in ("cash_cut", "rejection", "old_actual", "new_actual")))
        issues = {x["key"]: x["status"] for x in self.result["issues"]}
        self.assertEqual(issues, {MARCH_RIGHT: "UNKNOWN", "fixed/events/2020-04-08/CUSIP.00206R102": "UNKNOWN"})

    def test_exact_log_and_cumulative_controls(self):
        self.assertEqual(tuple(len(self.numbers[k]) for k in ("monthly", "cumulative", "omission")), (12, 12, 12))
        controls = run.verify_published(ROOT, self.result, self.numbers)
        rounded = {r["pair"]: r["net"].quantize(Decimal("0.01")) for r in controls}
        self.assertEqual(rounded, run.PUBLISHED_BP)
        with localcontext(prec=75):
            for step in (self.numbers["monthly"], self.numbers["cumulative"]):
                for row in step:
                    total = adapter.total(row["parts"][k] for k in adapter.PARTS)
                    self.assertIsNotNone(total.value)
                    self.assertLess(abs(total.value - row["net"]), Decimal("1e-58"))

    def test_cash_and_rejections_can_have_opposite_signs(self):
        feb = self.by_month["B-M", "2020-02-28"]
        march = self.by_month["B-M", "2020-03-31"]
        self.assertEqual(attribution.bp(feb["parts"]["cash_cut"].value), "176.677314359765")
        self.assertEqual(attribution.bp(march["parts"]["cash_cut"].value), "-136.448140491692")
        self.assertEqual(attribution.bp(march["parts"]["rejection"].value), "86.702999558051")

    def test_alternative_with_closed_duration_has_exact_old_position_share(self):
        whole = next(x for x in self.numbers["cumulative"] if x["pair"] == "B-M" and x["end"] == "2020-04-30")
        self.assertIsNone(whole["parts"]["initial"].value)
        old = whole["parts"]["old_actual"].value
        self.assertEqual(attribution.bp(old), "218.516399969014")
        self.assertEqual((old / whole["net"] * 100).quantize(Decimal("0.01")), Decimal("43.19"))

    def test_omitting_a_month_is_an_arithmetic_sign_check(self):
        changed = [x for x in self.numbers["omission"] if not x["same_sign_as_full"]]
        self.assertEqual([(x["pair"], x["omitted_end"], x["sign"]) for x in changed], [("H-M", "2020-03-31", 1)])
        self.assertEqual(changed[0]["remaining_bp"].quantize(Decimal("0.01")), Decimal("14.56"))

    def test_largest_security_is_selected_after_account_normalization(self):
        self.assertTrue(all(x["net"] is not None for x in self.numbers["combined_assets"]))
        greatest = attribution.top_preserved(self.numbers["combined_assets"], "B-M")
        self.assertEqual(greatest["security_id"], "CUSIP.278642103")
        self.assertEqual(greatest["net"].quantize(Decimal("0.01")), Decimal("263.72"))

    def test_chart_and_thesis_encode_scope(self):
        svg = presentation.figure(self.numbers["monthly"])
        self.assertEqual(ElementTree.fromstring(svg).attrib["role"], "img")
        for text in ("Отказы", "Перенос + цели", "−48,62", "+325,64", "2020", "б.п."):
            self.assertIn(text, svg)
        chapter = presentation.chapter(self.numbers, self.result["assets"])
        for text in ("+505,96", "+218,52", "43,19%", "CUSIP.233331107", "83 общим", "figure.svg"):
            self.assertIn(text, chapter)


class InputMutations(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.temp = Path(tmp.name)

    def mutate(self, source, table, change):
        folder = self.temp / source.name
        shutil.copytree(source, folder)
        path = folder / table
        with path.open(newline="") as file:
            reader = csv.DictReader(file)
            fields = reader.fieldnames
            revised = change(list(reader))
        with path.open("w", newline="") as file:
            writer = csv.DictWriter(file, fields)
            writer.writeheader()
            writer.writerows(revised)
        return folder

    def test_missing_end_price_keeps_exact_observed_nav_only(self):
        panel = self.mutate(ANALYSIS, "after.csv", lambda rows: [
            row for row in rows if (row["signal"], row["security_id"], row["point"])
            != ("2020-03-31", "CUSIP.278642103", "end")])
        out = adapter.analyze(panel, FIXED)
        self.assertEqual((out["status"], len(out["rows"])), ("UNKNOWN", 12))
        a = next(r for r in out["rows"] if r["model"] == "B" and r["signal"] == "2020-03-31")
        self.assertIsNone(a["net_micro"])
        self.assertEqual(a["observed_net_micro"], 13_991_950_324)
        self.assertEqual(a["net_terms"], {"after/2020-03-31/CUSIP.278642103/end": 318})

    def test_duplicate_signal_key_is_stop(self):
        panel = self.mutate(ANALYSIS, "before.csv", lambda rows: rows + rows[:1])
        out = adapter.analyze(panel, FIXED)
        self.assertEqual((out["status"], out["rows"]), ("STOP", []))
        self.assertEqual(out["issues"][0]["key"], "before.csv/H/2019-12-31/CUSIP.018802108")

    def test_missing_saved_order_is_unknown_without_invented_fill(self):
        folder = self.mutate(FIXED, "orders.csv", lambda rows: rows[1:])
        out = adapter.analyze(ANALYSIS, folder)
        self.assertEqual((out["status"], out["rows"]), ("UNKNOWN", []))
        self.assertEqual(out["issues"][0]["key"], "orders/B/2019-12-31/CUSIP.025537101")

    def test_payment_amount_does_not_enter_growth(self):
        def edit(rows):
            next(r for r in rows if r["action"] == "PAY_AFTER_TRADE")["amount_micro"] = "999999999"
            return rows
        folder = self.mutate(FIXED, "events.csv", edit)
        base = adapter.analyze(ANALYSIS, FIXED)
        result = adapter.analyze(ANALYSIS, folder)
        self.assertEqual(result, base)

    def test_input_hash_stop_and_missing_unknown(self):
        pins, issue = run.verify_inputs(ROOT)
        self.assertIsNone(issue)
        target = next(iter(pins))
        self.assertEqual(run.verify_inputs(self.temp)[1]["status"], "UNKNOWN")
        path = self.temp / target
        path.parent.mkdir(parents=True)
        path.write_text("changed", encoding="utf-8")
        self.assertEqual(run.verify_inputs(self.temp)[1]["status"], "STOP")


if __name__ == "__main__":
    unittest.main()
