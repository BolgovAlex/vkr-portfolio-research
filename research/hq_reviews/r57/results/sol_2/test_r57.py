from decimal import Decimal
import json
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory
import unittest
from xml.etree import ElementTree


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from attribution import COMPONENTS, matching_masks, masks_for, scale
from chapter import render_defense, render_section
from run import INPUTS, calculate, load_pinned, run


ROOT = HERE.parents[4]


class ChapterTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.inputs = load_pinned(ROOT)
        cls.tables = calculate(cls.inputs)
        cls.accounts = {(r["model"], r["fee_bp"], r["mode"], r["period"]): r
                        for r in cls.tables["accounts.csv"]}
        cls.pairs = {(r["pair"], r["fee_bp"], r["mode"], r["period"], r["method"]): r
                     for r in cls.tables["attribution.csv"]}
        cls.temporal = {(r["pair"], r["fee_bp"], r["mode"], r["period"]): r
                        for r in cls.tables["time_bridge.csv"]}

    def test_account_bridge_reconstructs_both_rates(self):
        self.assertEqual(len(self.accounts), 36)
        for row in self.accounts.values():
            self.assertEqual(row["start_micro"] + row["price_micro"] + row["income_micro"]
                             - row["charge_micro"], row["end_micro"])
            self.assertGreaterEqual(row["charge_micro"], 0)
        expected = {"H": (96247122347, 96150714490), "B": (98539326018, 98433990060),
                    "M": (96308984605, 96212675350)}
        for book, values in expected.items():
            self.assertEqual(tuple(self.accounts[book, fee, "MARK", "WHOLE"]["end_micro"]
                                   for fee in (3, 10)), values)

    def test_ledger_transfers_do_not_accrue_profit(self):
        rows = self.tables["transitions.csv"]
        self.assertEqual(len(rows), 240)
        b = {r["date"]: r for r in rows if (r["model"], r["fee_bp"]) == ("B", 10)}
        released = b["2020-02-06"]
        self.assertEqual(released["released_sales_micro"], 52151566230)
        self.assertEqual((released["delta_funds_micro"], released["income_micro"]), (0, 0))
        self.assertEqual(released["delta_nav_micro"], released["price_micro"])
        h = next(r for r in rows if (r["model"], r["fee_bp"], r["date"]) == ("H", 10, "2020-02-03"))
        self.assertEqual((h["conditional_payment_micro"], h["income_micro"]), (78720000, 0))

    def test_exit_charge_is_terminal_only(self):
        for book in "HBM":
            for fee in (3, 10):
                for period in ("JAN", "FEB", "WHOLE"):
                    mark = self.accounts[book, fee, "MARK", period]
                    end = self.accounts[book, fee, "EXIT", period]
                    self.assertEqual((mark["price_micro"], mark["income_micro"], mark["start_micro"]),
                                     (end["price_micro"], end["income_micro"], end["start_micro"]))
                    self.assertEqual(mark["end_micro"] - end["end_micro"], end["exit_charge_micro"])
                    self.assertEqual(end["charge_micro"] - mark["charge_micro"], end["exit_charge_micro"])
                    self.assertEqual(end["exit_charge_micro"] == 0, period == "JAN")
        gap = self.pairs["B-M", 10, "EXIT", "WHOLE", "END_SCALE"]
        self.assertEqual(gap["end_gap_micro"], 2232460730)

    def test_full_log_attribution_and_equal_nav_limit(self):
        self.assertEqual(scale(100000000000, 100000000000), Decimal("0.00000005"))
        row = self.pairs["B-M", 10, "MARK", "WHOLE", "END_SCALE"]
        self.assertEqual(tuple(row[f"{kind}_micro"] for kind in COMPONENTS),
                         (2372810000, -138600000, -12895290))
        self.assertEqual(row["period_delta_micro"], 2221314710)
        self.assertEqual(row["mean_bp"], Decimal("114.125312319384"))
        self.assertEqual(row["full_mean_above_threshold"], "YES")
        for r in self.pairs.values():
            values = [r[f"{name}_bp"] for name in COMPONENTS]
            self.assertLessEqual(abs(sum(values) - r["mean_bp"]), Decimal("0.000000000002"))

    def test_temporal_chain_uses_different_opening_values_in_february(self):
        feb = self.temporal["B-M", 10, "MARK", "FEB"]
        jan = self.temporal["B-M", 10, "MARK", "JAN"]
        self.assertEqual(jan["boundary_chain_mean_bp"], Decimal("-0.646992785741"))
        self.assertEqual(feb["actual_month_log_gap_bp"], Decimal("229.544610210250"))
        self.assertEqual(feb["prior_reweight_mean_bp"], Decimal("-0.035221135392"))
        self.assertEqual(feb["new_flow_mean_bp"], Decimal("114.807526240517"))
        self.assertEqual(feb["cumulative_at_start_mean_bp"], jan["cumulative_at_end_mean_bp"])
        self.assertEqual(feb["boundary_chain_mean_bp"] + jan["boundary_chain_mean_bp"],
                         feb["cumulative_at_end_mean_bp"])

    def test_complete_component_partition_and_strict_zero_case(self):
        rows = self.tables["component_sets.csv"]
        summary = self.tables["sign_summary.csv"]
        self.assertEqual(len(rows), 288)
        for r in summary:
            parts = [x for x in rows if all(x[k] == r[k] for k in ("pair", "period", "mode", "fee_bp"))]
            self.assertEqual({x["mask"] for x in parts}, set(range(8)))
            self.assertEqual(r["negative_masks"] + r["positive_masks"] + r["zero_masks"], 8)
            for x in parts:
                amount = sum(r[f"{k}_micro"] for i, k in enumerate(COMPONENTS) if x["mask"] & (1 << i))
                self.assertEqual(x["delta_micro"], amount)
                self.assertEqual(x["result_with_start_gap_micro"], r["actual_start_gap_micro"] + amount)
                if x["inclusion_minimal"] == "YES":
                    self.assertTrue(all(y["matches_period_strict_sign"] == "NO" for y in parts
                                        if y["mask"] != x["mask"] and y["mask"] & x["mask"] == y["mask"]))
        tied = masks_for({"price": 7, "income": -7, "charge": 0})
        self.assertEqual(matching_masks(tied, 0), (0, set(), set(), None))

    def test_prior_capital_can_prevent_a_component_from_reversing_end_rank(self):
        signs = {(r["pair"], r["period"]): r for r in self.tables["sign_summary.csv"]
                 if (r["fee_bp"], r["mode"]) == (10, "MARK")}
        jan = signs["B-M", "JAN"]
        self.assertEqual((jan["actual_period_delta_micro"], jan["smallest_sets"]),
                         (-13278490, "INCOME CHARGE"))
        feb = signs["H-M", "FEB"]
        self.assertEqual(feb["actual_start_gap_micro"], 20546370)
        self.assertEqual(feb["smallest_sets"], "PRICE CHARGE")
        self.assertEqual(feb["end_smallest_sets"], "PRICE")

    def test_chapter_limits_and_visible_caption(self):
        section = render_section(self.tables)
        self.assertTrue(section.startswith("## "))
        self.assertTrue(300 <= len(section.split()) <= 550)
        self.assertEqual(re.findall(r"(?<!!)\[[^\]]+\]\([^)]+\)", section), [])
        self.assertEqual(re.findall(r"!\[[^\]]+\]\(([^)]+)\)", section), ["figure.svg"])
        self.assertEqual(sum(line.startswith("| ---") for line in section.splitlines()), 1)
        self.assertNotRegex(section, r"FIXED|PRO_FORMA|STOP|UNKNOWN|R5[0-9]")
        self.assertEqual(render_defense(self.tables).count("\n### "), 2)

    def test_run_repeats_bytes_and_scope(self):
        with TemporaryDirectory() as work:
            fresh = Path(work) / "out"
            self.assertEqual(run(ROOT, fresh), 0)
            reference = HERE / "output"
            self.assertEqual(sorted(p.name for p in fresh.iterdir()),
                             sorted(p.name for p in reference.iterdir()))
            for path in fresh.iterdir():
                self.assertEqual(path.read_bytes(), (reference / path.name).read_bytes(), path.name)
            status = json.loads((fresh / "status.json").read_text(encoding="utf-8"))
            self.assertEqual((status["calculation"], status["submission"], status["exit_executability"]),
                             ("PASS", "STOP", "UNKNOWN"))
            svg = (fresh / "figure.svg").read_text(encoding="utf-8")
            self.assertTrue(1100 <= int(ElementTree.fromstring(svg).attrib["width"]) <= 1300)
            self.assertTrue(all(int(n) >= 16 for n in re.findall(r"font-size:(\d+)px", svg)))
            self.assertIn('fill="#ffffff"', svg)

    def test_changed_input_stops_with_artifact(self):
        with TemporaryDirectory() as work:
            root = Path(work)
            changed = root / INPUTS[0]
            changed.parent.mkdir(parents=True)
            changed.write_bytes((ROOT / INPUTS[0]).read_bytes() + b"\n")
            fresh = root / "out"
            self.assertEqual(run(root, fresh), 2)
            self.assertEqual({p.name for p in fresh.iterdir()}, {"status.json", "output.sha256"})
            status = json.loads((fresh / "status.json").read_text(encoding="utf-8"))
            self.assertEqual((status["calculation"], status["dependent"], status["submission"]),
                             ("UNKNOWN", "STOP", "STOP"))
            self.assertIn("Хеш входа не совпал", status["reason"])


if __name__ == "__main__":
    unittest.main()
