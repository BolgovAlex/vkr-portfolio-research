import itertools
import unittest
from fractions import Fraction

from bounds import BenchmarkConflict, benchmark_tables


def trade(model, day, issue, quantity, signal_cents, close_cents):
    return {
        "model": model,
        "signal": "2020-01-01",
        "execution": day,
        "security_id": issue,
        "symbol": issue,
        "signed_qty": quantity,
        "mark_cents": signal_cents,
        "price_cents": close_cents,
    }


class ReferenceBoundsTest(unittest.TestCase):
    def setUp(self):
        day = "2020-01-02"
        self.trades = [
            trade("B", day, "A", 3, 10, 12),
            trade("M", day, "A", -1, 10, 12),
            trade("H", day, "B", 2, 20, 19),
            trade("B", day, "B", 5, 20, 19),
            trade("M", day, "B", 1, 20, 19),
            trade("B", "2020-02-03", "B", -1, 23, 24),
            trade("M", "2020-02-03", "B", -1, 23, 24),
        ]
        self.prices = {"B": 30_000, "H": 15_000, "M": 0}
        self.statuses = {
            (model, fee): "FIXED" for model in ("B", "H", "M") for fee in (3, 10)
        }

    def test_bounds_agree_with_exhaustive_assignments(self):
        tables = benchmark_tables(self.trades, self.prices, self.statuses)
        for row in tables["reference_bounds.csv"]:
            label = row["pair"] or row["model"]
            models = label.split("-")
            possible = []
            for flags in itertools.product((False, True), repeat=3):
                selected = dict(zip(
                    (("2020-01-02", "A"), ("2020-01-02", "B"), ("2020-02-03", "B")),
                    flags, strict=True,
                ))
                totals = dict.fromkeys(self.prices, 0)
                for entry in self.trades:
                    key = (entry["execution"], entry["security_id"])
                    if selected[key]:
                        totals[entry["model"]] += (
                            10_000 * entry["signed_qty"] * (entry["price_cents"] - entry["mark_cents"])
                        )
                movement = totals[models[0]]
                if len(models) == 2:
                    movement -= totals[models[1]]
                possible.append(movement)
            self.assertEqual(row["movement_min_micro"], min(possible))
            self.assertEqual(row["movement_max_micro"], max(possible))
            self.assertEqual(row["movement_all_signal_micro"], possible[-1])
            self.assertEqual(row["reference_at_movement_min_micro"] - min(possible), row["price_micro"])
            self.assertEqual(row["reference_at_movement_max_micro"] - max(possible), row["price_micro"])

    def test_same_witness_applies_to_all_pairs_and_ties_choose_close(self):
        tables = benchmark_tables(self.trades, self.prices, self.statuses)
        witnesses = tables["reference_pair_witnesses.csv"]
        self.assertEqual(
            [w["movement_micro"] for w in witnesses],
            [-30_000, -10_000, -40_000, 60_000, 20_000, 80_000],
        )
        self.assertEqual(witnesses[2]["timing_share"], Fraction(4, 3))
        self.assertEqual(witnesses[2]["reference_share"], Fraction(-1, 3))
        rows = [r for r in tables["reference_choices.csv"] if r["execution"] == "2020-02-03"]
        self.assertEqual([r["choice"] for r in rows], ["CLOSE", "CLOSE"])
        self.assertTrue(all(w["signal_keys"] == 1 and w["close_keys"] == 2 for w in witnesses))
        for row in witnesses:
            self.assertEqual(row["reference_micro"] - row["movement_micro"], row["price_micro"])
            self.assertEqual(row["timing_share"] + row["reference_share"], 1)

    def test_zero_price_and_status_propagation(self):
        self.statuses["M", 3] = "PRO_FORMA"
        tables = benchmark_tables(self.trades, self.prices, self.statuses)
        by_model = next(r for r in tables["reference_bounds.csv"] if r["model"] == "M")
        self.assertIsNone(by_model["timing_share_at_movement_max"])
        self.assertIsNone(by_model["reference_share_at_movement_min"])
        self.assertEqual(by_model["share_status"], "UNDEFINED_ZERO_PRICE")
        result = {r["pair"]: r["status"] for r in tables["reference_bounds.csv"] if r["fee_bp"] == 3}
        self.assertEqual(result["H-M"], "PRO_FORMA")
        self.assertEqual(result["B-M"], "PRO_FORMA")
        self.assertEqual(result["B-H"], "FIXED")

    def test_conflicting_common_quotes_and_duplicate_keys_stop(self):
        with self.assertRaisesRegex(BenchmarkConflict, "Разные ориентиры"):
            benchmark_tables(
                [*self.trades, trade("H", "2020-01-02", "A", 5, 10, 13)], self.prices, self.statuses
            )
        with self.assertRaisesRegex(BenchmarkConflict, "Повтор книги"):
            benchmark_tables([*self.trades, self.trades[0]], self.prices, self.statuses)


if __name__ == "__main__":
    unittest.main()
