import csv
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

from adapter import process
from run import R58, load_calendar, run

ROLE = Path(__file__).resolve().parent
REPO = ROLE.parents[4]


class ResultsTest(unittest.TestCase):
    def test_pinned_calendar_and_downstream_price_slice(self):
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work)
            self.assertEqual(run(REPO, folder), 0)
            status = json.loads((folder / "status.json").read_text(encoding="utf-8"))
            example = json.loads((folder / "example.json").read_text(encoding="utf-8"))
            with (folder / "parity.csv").open(newline="", encoding="utf-8") as file:
                parity = list(csv.DictReader(file))
            with (folder / "settlement_calendar_differences.csv").open(newline="", encoding="utf-8") as file:
                settlement = list(csv.DictReader(file))
        self.assertEqual(status["year_slots"], "NOT_GRANTED")
        self.assertEqual((status["windows"], status["sessions"], status["daily_price_keys"]), (12, 252, 10319))
        self.assertEqual(sum(int(row["different_keys"]) for row in parity), 0)
        self.assertEqual(sum(int(row["first_session_release_known"]) for row in parity), 12)
        self.assertEqual([row["first_session"] for row in settlement], ["0"] * 4)
        self.assertEqual(status["window_summary"]["zero_position_gaps"], 40)
        self.assertEqual(status["window_summary"]["position_dependent_gaps"], 3)
        self.assertEqual([row["date"] for row in status["conditional_source_queue"]],
                         ["2020-06-12", "2020-10-08", "2020-12-14"])

        for op in ("marks", "prices"):
            self.assertEqual(process(example[op]["request"]), example[op]["response"])

        # Прием среза штатным адаптером на искусственном счете без заявок
        path = REPO / f"{R58}/results/sol_4/adapter.py"
        spec = importlib.util.spec_from_file_location("r58_market_control", path)
        if spec is None or spec.loader is None:
            self.fail("Адаптер R58 недоступен для проверки стыка")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        days = [d for dates, _ in load_calendar(REPO).values() for d in dates]
        prices = example["prices"]["response"]["prices"]
        request = {
            "op": "close", "date": "2020-12-30", "signal": "2020-11-30", "model": "H",
            "days": days, "orders": [], **prices,
        }
        account = {
            "model": "H", "date": "2020-12-29", "cash_micro": 0, "unsettled": [], "rights": [],
            "stock": {"CUSIP.58933Y105": 1}, "marks_cents": {"CUSIP.58933Y105": 3000}, "nav_micro": 30_000_000,
        }
        actual = module.process({**request, "account": account})
        self.assertEqual(actual["status"], "OK")
        self.assertEqual(list(actual["prices_cents"]), ["CUSIP.58933Y105"])
        account_with_pfe = {
            **account, "stock": {**account["stock"], "CUSIP.717081103": 1},
            "marks_cents": {**account["marks_cents"], "CUSIP.717081103": 2000},
            "nav_micro": 50_000_000,
        }
        blocked = module.process({**request, "account": account_with_pfe})
        self.assertEqual(blocked["status"], "UNKNOWN")
        self.assertEqual(blocked["issues"][0]["key"], "closes/2020-11-30/2020-12-30/CUSIP.717081103")

    def test_missing_kit_does_not_publish_prepared_slices(self):
        with tempfile.TemporaryDirectory() as work:
            repo = Path(work)
            folder = repo / "out"
            self.assertEqual(run(repo, folder), 2)
            self.assertEqual([path.name for path in folder.iterdir()], ["status.json"])
            status = json.loads((folder / "status.json").read_text(encoding="utf-8"))
        self.assertEqual(status["analysis"], "UNKNOWN")
        self.assertEqual(status["year_slots"], "NOT_GRANTED")
        self.assertEqual(status["issues"][0]["reason"], "PINNED_FILE_MISSING")


if __name__ == "__main__":
    unittest.main()
