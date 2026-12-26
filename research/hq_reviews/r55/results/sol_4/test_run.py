import csv
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path

from concessions import order_concessions
from run import build, trade_cost
from source import INPUT_DIR, MODELS, InputStop, load_funding, load_trades, source_rows

ROOT = Path(__file__).resolve().parents[5]


def order(size, price, limit, mark):
    return {
        "model": "H", "execution": "2020-02-03", "security_id": "TEST", "symbol": "TEST",
        "signed_qty": size, "price_cents": price, "limit_cents": limit, "mark_cents": mark,
    }


class RunTests(unittest.TestCase):
    def test_signed_signal_movement_and_fee(self):
        buy = trade_cost(order(5, 1001, 1010, 1000), 10)
        sell = trade_cost(order(-4, 990, 980, 1000), 10)
        favorable_sell = trade_cost(order(-4, 1010, 980, 1000), 3)
        self.assertEqual(buy, {
            "turnover_micro": 50_050_000, "movement_micro": 50_000,
            "fee_micro": 50_050, "total_micro": 100_050,
        })
        self.assertEqual(sell["total_micro"], 439_600)
        self.assertEqual(favorable_sell["movement_micro"], -400_000)

    def test_concession_components_and_clipping(self):
        buy = list(order_concessions(order(4, 30_005, 30_025, 30_005)))
        self.assertEqual([row["delta_cents"] for row in buy], [20, 20, 20])
        self.assertEqual(buy[0]["ideal_delta_cents"], Fraction(42_007, 2_000))
        self.assertEqual(buy[0]["cap_micro"], -40_140)
        self.assertEqual(buy[0]["fee_reprice_micro"], 240)
        self.assertEqual(buy[0]["difference_micro"], -39_900)

        sell = list(order_concessions(order(-3, 1003, 995, 1003)))
        self.assertEqual([row["delta_cents"] for row in sell], [Fraction(7021, 10_000), 0, 1])
        self.assertEqual(sell[2]["adverse_price_cents"], 1002)
        self.assertEqual(sell[2]["fee_reprice_micro"], -9)
        self.assertEqual(sell[2]["additional_micro"], 29_991)
        for row in buy + sell:
            self.assertEqual(
                row["difference_micro"],
                row["cap_micro"] + row["rounding_micro"] + row["fee_reprice_micro"],
            )

    def test_zero_slack_disallows_price_substitute(self):
        for row in order_concessions(order(-10, 5000, 5000, 5000)):
            self.assertEqual(row["additional_micro"], 0)
            self.assertEqual(row["slack"], "ZERO")
            self.assertEqual(row["difference_micro"], -350_000)

    def test_funding_equality_and_before_failure(self):
        trades = load_trades(ROOT)
        funding = load_funding(ROOT, trades)
        self.assertEqual([funding[model, 10] for model in MODELS], ["FIXED"] * 3)
        self.assertEqual([funding[model, 50] for model in MODELS], ["PRO_FORMA", "FIXED", "PRO_FORMA"])
        for stages in funding.stages.values():
            second = stages[-1]
            edge = second.last_funded_bp()
            self.assertEqual(second.amounts(edge)[-1], 0)
            self.assertLess(second.amounts(edge + Fraction(1, 1_000_000))[-1], 0)
        self.assertEqual(funding.at("H", 50, "2019-12-31"), "FIXED")

    def test_fails_closed_on_input_hash(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / INPUT_DIR).mkdir(parents=True)
            (root / INPUT_DIR / "positions.csv").write_bytes(b"edited")
            with self.assertRaisesRegex(InputStop, "SHA-256"):
                source_rows(root, "positions.csv")
            output = root / "out"
            self.assertEqual(build(root, output), 2)
            self.assertEqual([file.name for file in output.iterdir()], ["status.json"])
            self.assertIn('"analysis": "STOP"', (output / "status.json").read_text())

    def test_cost_artifacts_reconcile_to_saved_orders(self):
        trades = load_trades(ROOT)
        with tempfile.TemporaryDirectory() as temp:
            self.assertEqual(build(ROOT, Path(temp)), 0)
            result = Path(temp)
            with (result / "costs.csv").open(newline="", encoding="utf-8") as summary:
                totals = list(csv.DictReader(summary))
            with (result / "cost_by_trade.csv").open(newline="", encoding="utf-8") as detail:
                lines = list(csv.DictReader(detail))
            with (result / "pair_costs.csv").open(newline="", encoding="utf-8") as detail:
                pairs = [row for row in csv.DictReader(detail) if row["dimension"] == "PREFIX"]
            with (result / "concession_summary.csv").open(newline="", encoding="utf-8") as detail:
                concessions = list(csv.DictReader(detail))
        self.assertEqual(len(lines), 64 * 6)
        for row in totals:
            keyed = [line for line in lines if (line["model"], line["fee_bp"]) == (row["model"], row["fee_bp"])]
            for field in ("turnover_micro", "movement_micro", "fee_micro", "total_micro"):
                self.assertEqual(sum(int(line[field]) for line in keyed), int(row[field]))
            self.assertEqual(
                int(row["fee_micro"]) * 10_000, int(row["fee_bp"]) * int(row["turnover_micro"])
            )
            if row["fee_bp"] == "3":
                expected = sum(t["commission_micro"] for t in trades if t["model"] == row["model"])
                self.assertEqual(int(row["fee_micro"]), expected)

        by_rate = {(row["model"], row["fee_bp"]): row for row in totals}
        for row in pairs:
            left, right = row["pair"].split("-")
            a, b = by_rate[left, row["fee_bp"]], by_rate[right, row["fee_bp"]]
            self.assertEqual(int(row["total_diff_micro"]), int(a["total_micro"]) - int(b["total_micro"]))
            self.assertEqual(int(row["common_total_diff_micro"]), 0)
        zero_groups = [row for row in concessions if row["slack"] == "ZERO"]
        self.assertEqual(len(zero_groups), 9)
        self.assertTrue(all(int(row["orders"]) == 0 for row in zero_groups))


if __name__ == "__main__":
    unittest.main()
