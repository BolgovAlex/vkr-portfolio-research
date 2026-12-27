import csv
from fractions import Fraction
from itertools import product
import json
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from xml.etree import ElementTree


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from research.hq_reviews.r57.results.sol_1.inputs import DAILY, FILES, INTERIM, SECOND, load, register
from research.hq_reviews.r57.results.sol_1.study import ORDERS, Invested, calculate, sequence_splits


class StudyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        source = load(ROOT)
        cls.holdings, cls.quotes = source[2], source[4]
        cls.tables, cls.nav_gaps = calculate(*source)

    def test_substitution_algebra(self):
        splits = sequence_splits(Invested(1_000, 200), Invested(500, 50))
        self.assertEqual(splits, {
            "SCALE_FIRST": (50, 100),
            "MIX_FIRST": (100, 50),
            "MIDPOINT": (75, 75),
        })

    def test_price_holding_and_last_transition(self):
        expected = {
            ("H", "FIRST"): (78_707_680_000, 1_991_560_000),
            ("B", "FIRST"): (79_412_540_000, 2_772_310_000),
            ("M", "FIRST"): (78_764_050_000, 1_990_870_000),
            ("H", "SECOND"): (61_535_950_000, -5_960_540_000),
            ("B", "SECOND"): (48_844_710_000, -4_304_610_000),
            ("M", "SECOND"): (61_582_100_000, -5_895_980_000),
        }
        for fee in (3, 10):
            with self.subTest(fee=fee):
                prices = {(r["model"], r["period"]): (r["invested_micro"], r["price_micro"])
                          for r in self.tables["prices.csv"] if r["fee_bp"] == fee}
                self.assertEqual(prices, expected)
                subperiods = {(r["model"], r["window"]): r["price_micro"]
                              for r in self.tables["first_subperiods.csv"] if r["fee_bp"] == fee}
                for model in ("H", "B", "M"):
                    self.assertEqual(subperiods[model, "THROUGH_31_01"] + subperiods[model, "LAST_TRANSITION"],
                                     prices[model, "FIRST"][1])
                self.assertEqual(subperiods["B", "LAST_TRANSITION"] - subperiods["M", "LAST_TRANSITION"],
                                 714_120_000)
        self.assertEqual(self.nav_gaps, {3: 2_230_341_413, 10: 2_221_314_710})

    def test_price_for_fully_sold_issue_and_conflict(self):
        sid = "CUSIP.025537101"
        self.assertEqual(self.holdings["B", INTERIM][sid], 105)
        self.assertNotIn(sid, self.holdings["B", SECOND])
        self.assertEqual(self.quotes[SECOND, sid], 10_422)
        with self.assertRaisesRegex(ValueError, "расхождение общего значения"):
            register(self.quotes.copy(), (SECOND, sid), 10_423)

    def test_matched_buckets_restore_the_price_gap(self):
        positions = {}
        for row in self.tables["matched_quantities.csv"]:
            key = row["fee_bp"], row["pair"], row["window"]
            positions.setdefault(key, []).append(row)
            self.assertEqual(row["matched_shares"], min(row["left_shares"], row["right_shares"]))
            self.assertEqual(row["matched_shares"] + row["left_residual_shares"], row["left_shares"])
            self.assertEqual(row["matched_shares"] + row["right_residual_shares"], row["right_shares"])
            self.assertEqual(row["left_residual_price_micro"] - row["right_residual_price_micro"],
                             row["price_gap_micro"])
        self.assertEqual(len(positions), 24)
        for total in self.tables["matched_totals.csv"]:
            key = total["fee_bp"], total["pair"], total["window"]
            self.assertEqual(sum(r["matched_price_micro"] for r in positions[key]), total["matched_price_micro"])
            self.assertEqual(sum(r["price_gap_micro"] for r in positions[key]), total["price_gap_micro"])

    def test_centering_preserves_composition_totals(self):
        for subtotal in self.tables["mix.csv"]:
            key = subtotal["fee_bp"], subtotal["pair"], subtotal["period"]
            rows = [r for r in self.tables["mix_issues.csv"] if (r["fee_bp"], r["pair"], r["period"]) == key]
            avg_invested = Fraction(subtotal["left_invested_micro"] + subtotal["right_invested_micro"], 2)
            uncentered = sum(r["asset_return"] * r["weight_gap"] for r in rows) * avg_invested
            self.assertEqual(sum(r["left_weight"] for r in rows), 1)
            self.assertEqual(sum(r["right_weight"] for r in rows), 1)
            self.assertEqual(sum(r["mix_micro"] for r in rows), uncentered)
            self.assertEqual(uncentered, subtotal["mix_micro"])
        early = [r for r in self.tables["mix_issues.csv"]
                 if (r["fee_bp"], r["pair"], r["period"]) == (10, "B-M", "FIRST")]
        self.assertEqual([r["symbol"] for r in early[:3]], ["EVRG", "SYY", "AEP"])
        self.assertLess(early[0]["mix_micro"], 0)
        self.assertGreater(early[1]["mix_micro"], 0)
        self.assertEqual(early[2]["membership"], "LEFT_ONLY")

    def test_common_sequences_extrema_and_changes_of_dominance(self):
        cases = self.tables["sequence_cases.csv"]
        leading = {"B-H": "MIX SCALE", "H-M": "MIX", "B-M": "MIX SCALE"}
        self.assertEqual(len(cases), 24)
        for record in self.tables["sequence_ranges.csv"]:
            rows = [r for r in cases if (r["fee_bp"], r["pair"]) == (record["fee_bp"], record["pair"])]
            self.assertEqual({(r["first_order"], r["second_order"]) for r in rows}, set(product(ORDERS, repeat=2)))
            self.assertEqual({r["scale_micro"] + r["mix_micro"] for r in rows}, {record["price_micro"]})
            self.assertEqual(record["dominant_outcomes"], leading[record["pair"]])
            self.assertEqual(record["dominant_outcomes"], " ".join(sorted({r["dominant"] for r in rows})))
            for factor in ("scale", "mix"):
                for bound, extreme in (("low", min), ("high", max)):
                    term = factor + "_" + bound
                    witness = next(r for r in rows if r["scenario"] == record[term + "_scenario"])
                    self.assertEqual(witness[factor + "_micro"], extreme(r[factor + "_micro"] for r in rows))
                    self.assertEqual(witness[factor + "_micro"], record[term + "_micro"])
        chosen = [r for r in cases if (r["fee_bp"], r["pair"], r["first_order"]) == (10, "B-M", "SCALE_FIRST")]
        self.assertEqual({r["second_order"]: r["dominant"] for r in chosen},
                         {"SCALE_FIRST": "SCALE", "MIX_FIRST": "MIX"})


class ReleaseTests(unittest.TestCase):
    def test_release_matches_published_bytes(self):
        with TemporaryDirectory() as temporary:
            target = Path(temporary) / "repeat"
            subprocess.run([sys.executable, "-I", "-B", str(HERE / "run.py"), str(ROOT), str(target)], check=True)
            output = HERE / "output"
            self.assertEqual(sorted(p.name for p in target.iterdir()), sorted(p.name for p in output.iterdir()))
            for item in target.iterdir():
                with self.subTest(file=item.name):
                    self.assertEqual(item.read_bytes(), (output / item.name).read_bytes())
            receipt = json.loads((target / "receipt.json").read_bytes())
            self.assertEqual(receipt["status"], "OK")
            for field in ("submission", "S09_M2", "real_transition_2020_03_02"):
                self.assertEqual(receipt[field], "STOP")
            for field in ("real_execution", "actual_credit", "spendable_cash", "order_book"):
                self.assertEqual(receipt[field], "UNKNOWN")
            for name, count in receipt["output_rows"].items():
                with (target / name).open(encoding="utf-8", newline="") as stream:
                    self.assertEqual(sum(1 for _ in csv.DictReader(stream)), count)

    def test_incomplete_input_stops_with_unknown(self):
        with TemporaryDirectory() as temporary:
            sandbox = Path(temporary)
            module = sandbox / HERE.relative_to(ROOT)
            module.mkdir(parents=True)
            for name in ("run.py", "inputs.py", "study.py", "chapter.py", "manifest.json"):
                (module / name).write_bytes((HERE / name).read_bytes())
            for name in FILES:
                if name == DAILY:
                    continue
                path = sandbox / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes((ROOT / name).read_bytes())
            target = sandbox / "stop"
            result = subprocess.run([sys.executable, "-I", "-B", str(module / "run.py"), str(sandbox), str(target)])
            self.assertEqual(result.returncode, 1)
            self.assertEqual([p.name for p in target.iterdir()], ["receipt.json"])
            receipt = json.loads((target / "receipt.json").read_bytes())
            self.assertEqual((receipt["status"], receipt["source_status"], receipt["submission"]),
                             ("STOP", "UNKNOWN", "STOP"))
            self.assertIn(DAILY, receipt["reason"])

    def test_chapter_and_figure_contract(self):
        output = HERE / "output"
        section = (output / "section.md").read_text(encoding="utf-8")
        self.assertTrue(section.startswith("## "))
        self.assertTrue(300 <= len(re.findall(r"\b\w+\b", section)) <= 550)
        self.assertEqual(re.findall(r"!?\[[^]]*\]\(([^)]*)\)", section), ["figure.svg"])
        self.assertIn("![", section)
        self.assertEqual(len(re.findall(r"^\|[-:| ]+\|$", section, flags=re.MULTILINE)), 1)
        defense = (output / "defense.md").read_text(encoding="utf-8")
        self.assertEqual(len(re.findall(r"^## .+\?$", defense, flags=re.MULTILINE)), 2)
        svg = ElementTree.parse(output / "figure.svg").getroot()
        self.assertTrue(1100 <= int(svg.attrib["width"]) <= 1300)
        for label in svg.iter("{http://www.w3.org/2000/svg}text"):
            self.assertGreaterEqual(int(label.attrib["font-size"]), 16)


if __name__ == "__main__":
    unittest.main()
