import csv
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

from run import run

ROLE = Path(__file__).resolve().parent
REPO = ROLE.parents[4]


class ResultsTest(unittest.TestCase):
    def test_static_tables_and_standalone_example(self):
        with tempfile.TemporaryDirectory() as work:
            output = Path(work)
            self.assertEqual(run(REPO, output), 0)
            stats = json.loads((output / "status.json").read_text(encoding="utf-8"))
            with (output / "limits_summary.csv").open(newline="", encoding="utf-8") as file:
                total = next(r for r in csv.DictReader(file) if r["period"] == "YEAR" and r["cohort"] == "ALL")
            with (output / "gaps.csv").open(newline="", encoding="utf-8") as file:
                gaps = list(csv.DictReader(file))
            example = json.loads((output / "example.json").read_text(encoding="utf-8"))

        self.assertEqual((stats["windows"], stats["sessions"], stats["daily_price_keys"]), (12, 252, 10319))
        self.assertEqual(stats["annual_slots"], "NOT_GRANTED")
        self.assertEqual((stats["archived_fills_checked"], sum(stats["march_marks_checked"].values())), (64, 22))
        self.assertEqual(
            [int(total[k]) for k in ("keys", "limit_known", "buy_limit_fail", "sell_limit_fail")],
            [490, 489, 21, 13],
        )
        self.assertEqual(len(gaps), 43)
        self.assertEqual(sum(row["cohort"] == "ACTIVE" for row in gaps), 3)
        self.assertEqual(sum(bool(row["r25_event_type"]) for row in gaps), 14)

        spec = importlib.util.spec_from_file_location("standalone_sol_4", ROLE / "adapter.py")
        if spec is None or spec.loader is None:
            self.fail("Адаптер недоступен для интеграции")
        adapter = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(adapter)
        self.assertEqual(example["scope"], "SYNTHETIC_ONLY")
        self.assertEqual(adapter.process(example["request"]), example["response"])
        fills = example["response"]["fills"]
        self.assertEqual([row["filled"] for row in fills], [0, 3, -2])
        self.assertEqual([row["release"] for row in fills], [None, None, "2020-04-06"])

    def test_missing_pinned_evidence_preserves_unknown_and_admission(self):
        with tempfile.TemporaryDirectory() as work:
            repo = Path(work)
            output = repo / "out"
            self.assertEqual(run(repo, output), 2)
            self.assertEqual({path.name for path in output.iterdir()}, {"status.json"})
            stats = json.loads((output / "status.json").read_text(encoding="utf-8"))
        self.assertEqual(stats["analysis"], "UNKNOWN")
        self.assertEqual(stats["annual_slots"], "NOT_GRANTED")
        self.assertEqual(stats["issues"][0]["reason"], "PINNED_FILE_MISSING")


if __name__ == "__main__":
    unittest.main()
