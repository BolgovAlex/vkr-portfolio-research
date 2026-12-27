import csv
from decimal import Decimal
from fractions import Fraction as F
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from research.hq_reviews.r61.results.sol_1.adapter import BOOKS, DAILY_FIELDS, LOG_FIELDS, break_even, calendar, measure
from research.hq_reviews.r61.results.sol_1.fixtures import fixture, write_rows
from research.hq_reviews.r61.results.sol_1.run import PILOT, PILOT_END, main, quarter_from_published, validate_quarter


OUT = HERE / "output"


class CalendarTests(unittest.TestCase):
    def conflicting_closing(self, folder, later, repeated):
        path = folder / "B" / "daily.csv"
        with path.open(newline="") as stream:
            rows = list(csv.DictReader(stream))
        original = rows[repeated]
        original["archive_settled_usd"] = str(F(original["archive_settled_usd"]) + 99000 - F(original["archive_nav_usd"]))
        original["archive_nav_usd"] = "99000"
        duplicate = {**original, "archive_nav_usd": "81000",
                     "archive_settled_usd": str(F(original["archive_settled_usd"]) - 18000)}
        rows.insert(later + 1, duplicate)
        write_rows(path, DAILY_FIELDS, rows)

    def assert_prefix_before_conflict(self, answer, dates, repeated):
        self.assertEqual(answer["status"], "STOP")
        self.assertIn(f"B/daily/{dates[repeated]}", [issue["key"] for issue in answer["issues"]])
        if repeated == 0:
            self.assertIsNone(answer["last_common"])
            self.assertNotIn("accounts", answer)
            return
        self.assertEqual(answer["last_common"], dates[repeated - 1])
        for book in answer["accounts"].values():
            self.assertEqual([row["date"] for row in book["daily"]], dates[:repeated])
            self.assertEqual(book["end"], dates[repeated - 1])
        self.assertNotIn(99_000_000_000, [row["nav_micro"] for row in answer["accounts"]["B"]["daily"]])
        self.assertNotIn(81_000_000_000, [row["nav_micro"] for row in answer["accounts"]["B"]["daily"]])

    def test_duplicates_at_start_middle_and_end_cut_before_ambiguous_nav(self):
        for repeated in (0, 1, 2):
            with self.subTest(repeated=repeated), TemporaryDirectory() as temp:
                root = Path(temp) / "books"
                dates = fixture(root)
                self.conflicting_closing(root, repeated, repeated)
                answer = measure(root, dates[2])
                self.assert_prefix_before_conflict(answer, dates, repeated)

    def test_backdated_closing_invalidates_an_earlier_accepted_day(self):
        for duplicate_before_return in (False, True):
            with self.subTest(duplicate_before_return=duplicate_before_return), TemporaryDirectory() as temp:
                root = Path(temp) / "books"
                dates = fixture(root)
                self.conflicting_closing(root, later=4, repeated=1)
                if duplicate_before_return:
                    self.conflicting_closing(root, later=3, repeated=3)
                answer = measure(root, dates[5])
                self.assert_prefix_before_conflict(answer, dates, repeated=1)

    def test_duplicate_is_reported_when_another_book_misses_that_close(self):
        dates, _ = calendar()
        with TemporaryDirectory() as temp:
            root = Path(temp) / "books"
            fixture(root, omitted=("H", dates[1]))
            self.conflicting_closing(root, later=1, repeated=1)
            answer = measure(root, dates[2])
        self.assert_prefix_before_conflict(answer, dates, repeated=1)
        self.assertIn(f"H/daily/{dates[1]}", [issue["key"] for issue in answer["issues"]])

    def test_daily_stops_at_first_out_of_scope_date(self):
        with TemporaryDirectory() as temp:
            root = Path(temp) / "books"
            dates = fixture(root)
            path = root / "B" / "daily.csv"
            lines = path.read_text().splitlines()
            path.write_text("\n".join([*lines[:4], f"B,{dates[3]},", lines[2], "broken"]) + "\n", encoding="utf-8")
            answer = measure(root, dates[2])
        self.assertEqual((answer["status"], answer["last_common"]), ("OK", dates[2]))
        self.assertEqual([row["date"] for row in answer["accounts"]["B"]["daily"]], dates[:3])

    def test_full_artificial_year_and_accounting(self):
        with TemporaryDirectory() as temp:
            path = Path(temp) / "books"
            dates = fixture(path)
            report = measure(path, dates[-1])
        self.assertEqual((report["status"], report["last_common"]), ("OK", dates[-1]))
        for model in BOOKS:
            book = report["accounts"][model]
            self.assertEqual(book["transitions"], 252)
            self.assertEqual(len(book["daily"]), 253)
            self.assertEqual((book["submitted"], book["filled"], book["rejected"], book["partial"]), (3, 2, 1, 0))
            self.assertEqual(book["earned_micro"], 2_000_000)
            self.assertEqual(book["decomposition_status"], "OK")
            self.assertEqual(book["unattributed_micro"], 0)
            self.assertEqual(F(book["change_micro"]), F(book["price_micro"]) + F(book["earned_micro"]) - F(book["commission_micro"]))
            paid_day = book["daily"][3]
            self.assertEqual(paid_day["earned_micro"], 0)
            self.assertIsNotNone(book["drawdown"])
            self.assertGreater(F(book["drawdown"]), 0)
        for pair in report["pairs"].values():
            self.assertEqual(len(pair["windows"]), 12)
            self.assertLessEqual(abs(Decimal(pair["log_sum_residual_bp"])), Decimal("13e-18"))
            self.assertTrue(all(left["end"] == right["start"]
                                for left, right in zip(pair["windows"], pair["windows"][1:], strict=False)))

    def test_gap_and_unequal_ends_keep_only_common_prefix(self):
        dates, _ = calendar()
        tests = (
            ({"omitted": ("B", dates[20])}, dates[19], f"B/daily/{dates[20]}"),
            ({"truncated": ("M", dates[-3])}, dates[-3], f"M/daily/{dates[-2]}"),
        )
        for kwargs, expected, first_key in tests:
            with self.subTest(kwargs=kwargs), TemporaryDirectory() as temp:
                root = Path(temp) / "books"
                fixture(root, **kwargs)
                answer = measure(root, dates[-1])
            self.assertEqual((answer["status"], answer["last_common"]), ("UNKNOWN", expected))
            self.assertEqual(answer["issues"][0]["key"], first_key)
            self.assertEqual({book["end"] for book in answer["accounts"].values()}, {expected})
            self.assertEqual({book["daily"][-1]["date"] for book in answer["accounts"].values()}, {expected})

    def test_missing_fill_preserves_growth_but_does_not_invent_fee(self):
        with TemporaryDirectory() as temp:
            folder = Path(temp) / "books"
            dates = fixture(folder)
            path = folder / "H" / "fills.csv"
            with path.open(newline="") as stream:
                rows = list(csv.DictReader(stream))[1:]
            write_rows(path, LOG_FIELDS["fills"], rows)
            report = measure(folder, dates[-1])
        self.assertEqual((report["status"], report["last_common"]), ("UNKNOWN", dates[-1]))
        self.assertEqual(report["issues"][0]["key"], "H/2019-12-31/fills/SYN_A")
        self.assertIsNotNone(report["accounts"]["H"]["log_growth_bp"])
        self.assertIsNone(report["accounts"]["H"]["commission_micro"])
        self.assertIsNone(report["accounts"]["H"]["gross_turnover_micro"])
        self.assertEqual(report["pairs"]["H-M"]["break_even"]["status"], "UNKNOWN")
        self.assertIsNotNone(report["accounts"]["M"]["gross_turnover_micro"])

    def test_inconsistent_rights_create_stop_at_source(self):
        with TemporaryDirectory() as temp:
            folder = Path(temp) / "books"
            dates = fixture(folder)
            path = folder / "rights.json"
            entries = json.loads(path.read_bytes())
            next(row for row in entries if row["date"] == dates[2] and row["model"] == "H")["earned"][0]["amount_micro"] += 1
            path.write_text(json.dumps(entries), encoding="utf-8")
            report = measure(folder, dates[-1])
        self.assertEqual(report["status"], "STOP")
        self.assertEqual(report["issues"][0]["key"], f"H/rights/{dates[2]}")


class ThresholdTests(unittest.TestCase):
    def test_positive_tie_and_no_solution_cases(self):
        example = break_even(101, 100, 20, 10)
        self.assertEqual(example["kind"], "UNIQUE")
        self.assertEqual(example["additional_fee_bp"], 1000)
        self.assertEqual(example["common_end_micro"], 99)
        zero = break_even(100, 100, 20, 10)
        self.assertEqual((zero["kind"], zero["additional_fee_bp"]), ("UNIQUE", 0))
        flat = break_even(100, 100, 20, 20)
        self.assertEqual(flat["kind"], "ALL_ADMISSIBLE")
        self.assertEqual(flat["upper_exclusive_bp"], 50_000)
        self.assertEqual(break_even(99, 100, 20, 20)["kind"], "NONE")
        self.assertLess(break_even(99, 100, 20, 10)["algebraic_bp"], 0)
        self.assertEqual(break_even(100, 30, 30, 20)["kind"], "NONE")
        self.assertEqual(break_even(100, 30, None, 20)["status"], "UNKNOWN")


class PublishedControls(unittest.TestCase):
    def test_pilot_to_0302_uses_exact_fractions_and_preserves_unknown_rights(self):
        report = measure(ROOT / PILOT, PILOT_END)
        self.assertEqual((report["status"], report["last_common"]), ("OK", PILOT_END))
        self.assertEqual([(m, report["accounts"][m]["filled"]) for m in BOOKS], [("H", 22), ("B", 20), ("M", 22)])
        b = report["accounts"]["B"]
        self.assertEqual((b["transitions"], b["end_nav_micro"], b["commission_micro"]), (22, 102820186018, 45143982))
        self.assertEqual((b["gross_turnover_micro"], b["price_micro"]), (150479940000, 2772310000))
        self.assertIsNone(b["earned_micro"])
        self.assertEqual(b["unattributed_micro"], 93020000)
        self.assertEqual(b["decomposition_status"], "UNKNOWN")
        self.assertEqual(report["diagnostics"][0]["key"], "rights.json")

    def test_quarter_reconstructed_without_pilot(self):
        with patch("research.hq_reviews.r61.results.sol_1.run.measure", side_effect=AssertionError("обращение к пилоту")):
            dates, books, pairs, panel, trades, earned = quarter_from_published()
            checks, pair_checks = validate_quarter(dates, books, pairs, panel, trades, earned)
        self.assertEqual((len(dates), len(checks), len(pair_checks)), (63, 12, 12))
        self.assertEqual((books["B"]["peak"], books["B"]["trough"]), ("2020-02-14", "2020-03-23"))
        row = pairs["B-M"]
        self.assertEqual(row["final_nav_gap_micro"], 1726808417)
        self.assertEqual(row["prefee_nav_gap_micro"], 1728950000)
        self.assertEqual(row["commission_effect_micro"], -2141583)
        self.assertEqual(row["gross_turnover_gap_micro"], 7138610000)
        self.assertEqual(row["additional_1bp_effect_micro"], -713861)
        self.assertEqual(row["break_even"]["additional_fee_bp"], F(1726808417, 713861))
        self.assertEqual([item["end"] for item in row["windows"]], ["2020-01-31", "2020-02-28", "2020-03-31"])

    def test_byte_repeat_without_external_processes(self):
        with TemporaryDirectory() as temp:
            output = Path(temp) / "replay"
            with patch.object(subprocess, "Popen", side_effect=AssertionError("внешний процесс")):
                self.assertEqual(main([str(ROOT), str(output)]), 0)
            expected = sorted(f.name for f in OUT.iterdir())
            self.assertEqual(sorted(f.name for f in output.iterdir()), expected)
            for name in expected:
                self.assertEqual((output / name).read_bytes(), (OUT / name).read_bytes(), name)


if __name__ == "__main__":
    unittest.main()
