import tempfile
import unittest
from pathlib import Path

from depth import chart_inputs, depth_tables, exit_amounts, shares_beyond
from source import DATE, INPUTS, InputStop, load_states, load_terminal, source_rows

ROOT = Path(__file__).resolve().parents[5]


class DepthTests(unittest.TestCase):
    def test_fee_is_charged_on_reduced_nominal(self):
        amounts = exit_amounts(nominal=50_000, beyond=3, fee=10, step=50)
        self.assertEqual(amounts["mark_fee_micro"], 500_000)
        self.assertEqual(amounts["price_loss_micro"], 1_500_000)
        self.assertEqual(amounts["fee_change_micro"], -1_500)
        self.assertEqual(amounts["extra_loss_micro"], 1_498_500)
        self.assertEqual(amounts["loss_micro"], 1_998_500)
        self.assertEqual(amounts["proceeds_micro"], 9_990 * (50_000 - 150))

    def test_no_first_level_full_first_level_and_zero_step(self):
        book = {"A": 5, "B": 1}
        self.assertEqual(shares_beyond(book, 0), 6)
        self.assertEqual(shares_beyond(book, 1), 4)
        self.assertEqual(shares_beyond(book, 5), 0)
        self.assertEqual(exit_amounts(2000, 0, 10, 100), exit_amounts(2000, 6, 10, 0))
        self.assertEqual(exit_amounts(60, 6, 10, 10)["proceeds_micro"], 0)

    def test_grid_closes_and_preserves_input_statuses(self):
        books, marks, symbols = load_terminal(ROOT)
        states = load_states(ROOT, books, marks)
        tables = depth_tables(books, marks, symbols, states)
        grid = tables["depth.csv"]
        self.assertEqual(len(grid), 3 * 6 * 7 * 7)
        self.assertEqual({row["date"] for row in grid}, {DATE})
        for row in grid:
            state = states[row["model"], row["fee_bp"]]
            self.assertEqual(row["status"], state["status"])
            self.assertEqual(
                row["nav_exit_micro"],
                state["cash_micro"] + state["rights_micro"] + row["proceeds_micro"],
            )
            self.assertEqual(
                row["loss_micro"],
                row["mark_fee_micro"] + row["price_loss_micro"] + row["fee_change_micro"],
            )
        for row in (r for r in grid if r["fee_bp"] == 10 and r["d"] == 0):
            issues = [
                candidate for candidate in tables["no_first_level_by_issue.csv"]
                if (candidate["model"], candidate["k"]) == (row["model"], row["k"])
            ]
            self.assertEqual(sum(r["loss_micro"] for r in issues), row["loss_micro"])
            self.assertEqual(sum(r["shares"] for r in issues), row["beyond"])

    def test_depth_thresholds_on_chart_use_exact_closed_boundary(self):
        books, marks, _ = load_terminal(ROOT)
        excess, thresholds = chart_inputs(books, marks)
        for model, first in thresholds.items():
            self.assertGreater(excess[model][first - 1], 0)
            self.assertLessEqual(excess[model][first], 0)
        self.assertEqual(thresholds, {"H": 105, "B": 74, "M": 102})

    def test_source_hash_mismatch_fails_closed(self):
        with tempfile.TemporaryDirectory() as work:
            repo = Path(work)
            (repo / INPUTS).mkdir(parents=True)
            (repo / INPUTS / "terminal.csv").write_bytes(b"edited")
            with self.assertRaisesRegex(InputStop, "SHA-256"):
                source_rows(repo, "terminal.csv")


if __name__ == "__main__":
    unittest.main()
