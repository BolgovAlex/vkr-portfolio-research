import csv
from fractions import Fraction
import json
from pathlib import Path
import tempfile
import unittest

from adapter import process
from run import run

ROLE = Path(__file__).resolve().parent
REPO = ROLE.parents[4]


def read_csv(path):
    with path.open(newline="", encoding="utf-8") as file:
        return list(csv.DictReader(file))


class ResultsTest(unittest.TestCase):
    def test_pinned_price_conditions_and_candidate_boundary(self):
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work)
            self.assertEqual(run(REPO, folder), 0)
            status = json.loads((folder / "status.json").read_text(encoding="utf-8"))
            real = json.loads((folder / "real_price_gates.json").read_text(encoding="utf-8"))
            synthetic = json.loads((folder / "candidate_examples.json").read_text(encoding="utf-8"))
            causes = read_csv(folder / "price_evidence_summary.csv")
            thresholds = read_csv(folder / "gap_thresholds.csv")
            regimes = read_csv(folder / "threshold_regimes.csv")

        self.assertEqual(status["annual_slots"], "NOT_GRANTED")
        self.assertEqual(status["market_candidates_admitted"], 0)
        self.assertEqual(len(thresholds), 43)
        self.assertEqual(len(causes), 4)
        self.assertEqual([row["date"] for row in real], ["2020-06-12", "2020-10-08", "2020-12-14"])
        for row in real:
            self.assertEqual(row["response"]["status"], "UNKNOWN")
            self.assertNotIn("candidate", row["response"])
        for name, row in synthetic.items():
            self.assertEqual(process(row["request"]), row["response"], name)

        dte = next(row for row in thresholds if row["date"] == "2020-03-13")
        self.assertEqual(dte["symbol"], "DTE")
        self.assertEqual(dte["first_exit_refused_above_cents"], "1055")
        self.assertEqual(Fraction(dte["first_exit_refused_above_bp"]), Fraction(659375, 729))
        self.assertEqual(
            [dte["first_exit_refusal_whole_cents"], dte["first_exit_refusal_whole_bp"]],
            ["1056", "905"],
        )
        self.assertEqual(dte["stop_at_next_signal_if_first_exit_refused"], "2020-03-31")
        self.assertLess(int(dte["buy_max_inclusive_cents"]), int(dte["first_exit_refused_above_cents"]))
        equal_shock = [row for row in regimes if row["axis"] == "EQUAL"]
        self.assertTrue(all(not row["new_gaps_immediately_above"] for row in equal_shock))

    def test_missing_kit_preserves_unknown_and_not_granted(self):
        with tempfile.TemporaryDirectory() as work:
            repo = Path(work)
            folder = repo / "out"
            self.assertEqual(run(repo, folder), 2)
            self.assertEqual({path.name for path in folder.iterdir()}, {"status.json"})
            status = json.loads((folder / "status.json").read_text(encoding="utf-8"))
        self.assertEqual(status["analysis"], "UNKNOWN")
        self.assertEqual(status["annual_slots"], "NOT_GRANTED")
        self.assertEqual(status["issues"][0]["reason"], "PINNED_FILE_MISSING")


if __name__ == "__main__":
    unittest.main()
