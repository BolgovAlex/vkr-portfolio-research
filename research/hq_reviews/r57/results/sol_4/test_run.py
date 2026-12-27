import csv
import tempfile
import unittest
from collections import defaultdict
from fractions import Fraction
from pathlib import Path
from xml.etree import ElementTree

from run import build
from source import CENT_MICRO, INPUTS, load_case
from timing import timing_tables, trade_amounts

ROOT = Path(__file__).resolve().parents[5]


class ReportTests(unittest.TestCase):
    def test_signed_nominals_and_cost_for_buy_and_sell(self):
        values = {"mark_cents": 10_000, "price_cents": 9800}
        buy = trade_amounts({**values, "signed_qty": 2}, 10)
        sell = trade_amounts({**values, "signed_qty": -2}, 10)
        self.assertEqual(buy["movement_micro"], -4_000_000)
        self.assertEqual(sell["movement_micro"], 4_000_000)
        self.assertEqual(sell["close_notional_micro"], -196_000_000)
        self.assertEqual(sell["fee_micro"], buy["fee_micro"])
        self.assertEqual(sell["fee_micro"], 196_000)

    def test_holding_reconciles_and_trade_split_covers_whole(self):
        case = load_case(ROOT)
        tables = timing_tables(case)
        self.assertEqual(len(tables["timing_by_trade.csv"]), 128)
        self.assertEqual(len(tables["timing_by_date_side.csv"]), 24)
        self.assertEqual(len(tables["holding_price.csv"]), 12)
        for total in tables["timing.csv"]:
            key = total["model"], total["fee_bp"]
            holds = [r for r in tables["holding_price.csv"] if (r["model"], r["fee_bp"]) == key]
            grouped = [r for r in tables["timing_by_date_side.csv"] if (r["model"], r["fee_bp"]) == key]
            self.assertEqual(total["reference_micro"] - total["movement_micro"], total["price_micro"])
            self.assertEqual(total["price_micro"], sum(r["price_micro"] for r in holds))
            self.assertEqual(total["movement_micro"], sum(r["movement_micro"] for r in grouped))
            self.assertEqual(total["end_micro"], case.end_nav[key])

    def test_shared_witness_reconstructs_all_pairs_and_chapter_format(self):
        case = load_case(ROOT)
        with tempfile.TemporaryDirectory() as work:
            output = Path(work)
            self.assertEqual(build(ROOT, output), 0)
            with (output / "reference_choices.csv").open(newline="", encoding="utf-8") as file:
                choices = list(csv.DictReader(file))
            with (output / "reference_pair_witnesses.csv").open(newline="", encoding="utf-8") as file:
                witnesses = list(csv.DictReader(file))
            section = (output / "section.md").read_text(encoding="utf-8")
            defense = (output / "defense.md").read_text(encoding="utf-8")
            figure = ElementTree.parse(output / "figure.svg").getroot()

        self.assertTrue(section.startswith("## "))
        self.assertGreaterEqual(len(section.split()), 300)
        self.assertLessEqual(len(section.split()), 550)
        self.assertEqual(section.count("](figure.svg)"), 1)
        self.assertEqual(section.count("]("), 1)
        self.assertEqual(section.count("| --- |"), 1)
        self.assertEqual(defense.count("?**"), 2)
        self.assertTrue(1100 <= int(figure.attrib["width"]) <= 1300)

        self.assertEqual(len(choices), 62)
        self.assertEqual(len(witnesses), 6)
        for scenario in ("B_M_MIN_MOVEMENT", "B_M_MAX_MOVEMENT"):
            selected = {
                (row["execution"], row["security_id"]): int(row["reference_cents"])
                for row in choices if row["scenario"] == scenario
            }
            movement = defaultdict(int)
            for trade in case.trades:
                key = trade["execution"], trade["security_id"]
                movement[trade["model"]] += (
                    CENT_MICRO * trade["signed_qty"] * (trade["price_cents"] - selected[key])
                )
            for row in (r for r in witnesses if r["scenario"] == scenario):
                left, right = row["pair"].split("-")
                price, reference, diff = (int(row[k]) for k in ("price_micro", "reference_micro", "movement_micro"))
                self.assertEqual(diff, movement[left] - movement[right])
                self.assertEqual(price, reference - diff)
                self.assertEqual(Fraction(row["reference_share"]) + Fraction(row["timing_share"]), 1)

    def test_invalid_source_stops_with_unknown(self):
        with tempfile.TemporaryDirectory() as work:
            repo = Path(work)
            (repo / INPUTS).mkdir(parents=True)
            (repo / INPUTS / "positions.csv").write_bytes(b"edited")
            output = repo / "out"
            self.assertEqual(build(repo, output), 2)
            self.assertEqual({p.name for p in output.iterdir()}, {"status.json"})
            status = (output / "status.json").read_text(encoding="utf-8")
            self.assertIn('"analysis": "STOP"', status)
            self.assertIn('"dependent_result": "UNKNOWN"', status)


if __name__ == "__main__":
    unittest.main()
