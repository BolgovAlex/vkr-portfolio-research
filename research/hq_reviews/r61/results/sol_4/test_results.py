import csv
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from run import run

REPO = Path(__file__).resolve().parents[5]


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def read_csv(path):
    with path.open(encoding="utf-8", newline="") as source:
        return list(csv.DictReader(source))


class PublishedInputTest(unittest.TestCase):
    def test_static_results_keep_data_and_authorization_unchanged(self):
        with TemporaryDirectory() as work:
            out = Path(work)
            self.assertEqual(run(REPO, out), 0)

            status = read_json(out / "status.json")
            self.assertEqual(status["analysis"], "OK")
            self.assertEqual(status["annual_slots"], "NOT_GRANTED")
            self.assertEqual(status["strict_2020_03_02"], "STOP")
            self.assertEqual(status["data_status_for_three_keys"], "UNKNOWN")
            self.assertEqual(status["rows_applied"], 0)

            prepared = read_json(out / "proposals.json")["proposals"]
            nominal = {entry["proposal"]["key"]: entry["proposal"] for entry in prepared if entry["path"] == "nominal"}
            zero = {entry["proposal"]["key"]: entry["proposal"] for entry in prepared if entry["path"] == "zero"}
            self.assertEqual(len(prepared), 6)
            self.assertEqual(len(nominal), 3)
            self.assertEqual(nominal, zero)
            for proposal in nominal.values():
                self.assertEqual(proposal["scope"], "SCENARIO_ONLY")
                self.assertEqual(proposal["authorization"], "NOT_GRANTED")

            proofs = read_csv(out / "unchanged_rows.csv")
            self.assertCountEqual([row["rows"] for row in proofs], ["10319", "490", "490"])
            for row in proofs:
                self.assertEqual(row["canonical_before"], row["canonical_after"])
                self.assertEqual(row["rows_applied"], "0")

            daily = read_csv(out / "daily_availability.csv")
            self.assertEqual(len(daily), 252)
            self.assertEqual(sum(int(row["baseline_close_unknown"]) for row in daily), 43)
            for row in daily:
                self.assertEqual(row["baseline_close_unknown"], row["proposal_only_close_unknown"])
                self.assertEqual(row["baseline_close_admitted"], row["proposal_only_close_admitted"])

            changes = read_csv(out / "first_limit_changes.csv")
            sale, = (row for row in changes if (row["scope"], row["cohort"], row["side"]) == ("ANNUAL", "ALL", "sell"))
            self.assertEqual(sale["threshold_inclusive_bp"], "120000/4279")
            self.assertEqual(sale["first_failing_whole_bp"], "29")
            self.assertEqual(sale["first_failing_whole_unrounded_bp"], "30")
            self.assertEqual(sale["witness_symbols_bp"], "PEG")

    def test_missing_kit_does_not_authorize_scenario(self):
        with TemporaryDirectory() as work:
            root = Path(work)
            out = root / "out"
            self.assertEqual(run(root, out), 2)
            self.assertEqual(list(out.iterdir()), [out / "status.json"])
            status = read_json(out / "status.json")
            self.assertEqual(status["analysis"], "UNKNOWN")
            self.assertEqual(status["conditional_path_admission"], "NOT_GRANTED")
            self.assertEqual(status["issues"][0]["reason"], "PINNED_FILE_MISSING")


if __name__ == "__main__":
    unittest.main()
