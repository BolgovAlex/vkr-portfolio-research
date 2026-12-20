"""Проверки CLI на измененных копиях архива и подмене байтов входа."""
import copy
import csv
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

MODULE = Path(__file__).resolve().parent
sys.path.insert(0, str(MODULE))

import archive_check as check


class ArchiveProbes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = check.from_git(MODULE, "rev-parse", "--show-toplevel").decode().strip()
        cls.inputs = check.pinned_inputs(cls.root)
        archive = check.decode(cls.inputs[check.ARCHIVE])["branches"]
        cls.books = {key: archive[key] for key in check.BOOKS.values()}

    def run_candidate(self, mutate, scope="archive"):
        books = copy.deepcopy(self.books)
        if scope == "cut":
            for book in books.values():
                book["daily"] = [row for row in book["daily"] if row["date"] <= check.CUTOFF]
        mutate(books)
        with tempfile.TemporaryDirectory() as test_dir:
            root = Path(test_dir)
            supplied = root / "tables.json"
            supplied.write_text(json.dumps({"branches": books}, ensure_ascii=False))
            out = root / "output"
            proc = subprocess.run(
                [sys.executable, "-I", "-B", str(MODULE / "archive_check.py"), "--tables", str(supplied),
                 "--scope", scope, "--out", str(out)], capture_output=True, text=True,
            )
            self.assertTrue((out / "archive_checks.csv").is_file(), proc.stderr)
            with (out / "archive_checks.csv").open(newline="", encoding="utf-8") as stream:
                rows = {(r["book"], r["layer"]): r for r in csv.DictReader(stream)}
            return proc.returncode, check.decode((out / "summary.json").read_bytes()), rows

    def test_published_archive_and_old_stop(self):
        artifacts, summary = check.calculate(self.inputs, None, "archive")
        self.assertEqual(summary["archive_hashes"], {"matched": 12, "total": 12})
        self.assertEqual(summary["archive_order_checks"], {"passed": 12, "total": 12})
        self.assertEqual((summary["raw_evaluations_per_book"], summary["cut_evaluations_per_book"],
                          summary["cut_transitions_per_book"]), (254, 253, 252))
        old = summary["old_markowitz_identity"]
        self.assertEqual((old["status"], old["matched"], old["total"]), ("STOP", 0, 4))
        self.assertEqual(summary["weighted_markowitz_risk"], "UNKNOWN")
        self.assertEqual(artifacts["archive_checks.csv"].count(b"\n"), 13)

    def test_correct_external_slice(self):
        code, summary, rows = self.run_candidate(lambda books: None, "cut")
        self.assertEqual((code, summary["archive_status"], rows["M", "daily"]["checked_rows"]), (0, "PASS", "253"))

    def test_object_properties_inside_row_may_move(self):
        def mutate(books):
            model = books[check.BOOKS["M"]]
            signal = model["signals"][check.ORIGIN]
            model["signals"][check.ORIGIN] = dict(reversed(list(signal.items())))
        code, summary, _ = self.run_candidate(mutate)
        self.assertEqual((code, summary["archive_checks_passed"]), (0, 12))

    def test_replace_cutoff_with_december_31_same_length(self):
        def mutate(books):
            daily = books[check.BOOKS["M"]]["daily"]
            daily[-2]["date"] = check.LAST
        code, summary, rows = self.run_candidate(mutate)
        row = rows["M", "daily"]
        difference = json.loads(row["order_difference"])
        self.assertEqual((code, row["status"], row["input_rows"], row["checked_rows"]), (1, "STOP", "254", "252"))
        self.assertEqual(difference, {"path": [252], "expected": check.CUTOFF, "observed": check.LAST})
        self.assertEqual(summary["archive_checks_passed"], 11)

    def test_cutoff_substitution_on_cut_tables(self):
        def mutate(books):
            books[check.BOOKS["H"]]["daily"][-1]["date"] = check.LAST
        code, _, rows = self.run_candidate(mutate, "cut")
        row = rows["H", "daily"]
        self.assertEqual((code, row["hash_status"], row["order_status"]), (1, "STOP", "STOP"))
        self.assertEqual(json.loads(row["order_difference"])["path"], [252])

    def test_submission_packets_swap(self):
        def mutate(books):
            submitted = books[check.BOOKS["H"]]["submitted"]
            submitted[0], submitted[1] = submitted[1], submitted[0]
        code, summary, rows = self.run_candidate(mutate)
        row = rows["H", "submitted"]
        self.assertEqual((code, summary["archive_checks_passed"], row["hash_status"], row["order_status"]),
                         (1, 11, "STOP", "STOP"))
        self.assertEqual(json.loads(row["order_difference"])["path"], [0, 0])

    def test_submission_rows_swap_within_one_packet(self):
        def mutate(books):
            orders = books[check.BOOKS["H"]]["submitted"][0][2]
            orders[0], orders[1] = orders[1], orders[0]
        code, _, rows = self.run_candidate(mutate)
        row = rows["H", "submitted"]
        self.assertEqual((code, row["hash_status"], row["order_status"]), (1, "STOP", "STOP"))
        self.assertEqual(json.loads(row["order_difference"])["path"], [0, 1, 0])

    def test_signals_date_order_has_same_hash(self):
        def mutate(books):
            model = books[check.BOOKS["M"]]
            model["signals"] = dict(reversed(list(model["signals"].items())))
        code, summary, rows = self.run_candidate(mutate)
        row = rows["M", "signals"]
        self.assertEqual((code, row["hash_status"], row["order_status"], row["status"]), (1, "PASS", "STOP", "STOP"))
        self.assertEqual(summary["archive_hashes"], {"matched": 12, "total": 12})

    def test_one_money_value(self):
        def mutate(books):
            books[check.BOOKS["B"]]["daily"][0]["settled_cash_usd"] = "99999.99"
        code, _, rows = self.run_candidate(mutate)
        row = rows["B", "daily"]
        self.assertEqual((code, row["hash_status"], row["order_status"]), (1, "STOP", "PASS"))
        self.assertEqual(json.loads(row["value_difference"]), {
            "path": [0, "settled_cash_usd"], "expected": "100000", "observed": "99999.99"
        })

    def test_missing_table_keeps_independent_coverage(self):
        def mutate(books):
            del books[check.BOOKS["H"]]["fills"]
        code, summary, rows = self.run_candidate(mutate)
        self.assertEqual((code, summary["archive_status"], summary["archive_checks_passed"], rows["H", "fills"]["status"]),
                         (1, "UNKNOWN", 11, "UNKNOWN"))

    def test_missing_daily_row(self):
        def mutate(books):
            del books[check.BOOKS["B"]]["daily"][1]
        code, _, rows = self.run_candidate(mutate)
        row = rows["B", "daily"]
        difference = json.loads(row["order_difference"])
        self.assertEqual((code, row["hash_status"], row["order_status"]), (1, "STOP", "STOP"))
        self.assertEqual((difference["path"], difference["expected"]), ([1], "2020-01-02"))

    def test_malformed_book_keeps_other_books(self):
        def mutate(books):
            books[check.BOOKS["H"]] = None
        code, summary, rows = self.run_candidate(mutate)
        self.assertEqual((code, summary["archive_status"], summary["archive_checks_passed"]), (1, "STOP", 8))
        for layer in check.LAYERS:
            self.assertEqual(rows["H", layer]["status"], "STOP")

    def test_existing_output_cannot_mix_two_runs(self):
        with tempfile.TemporaryDirectory() as test_dir:
            root = Path(test_dir)
            destination = root / "output"
            cmd = [sys.executable, "-I", "-B", str(MODULE / "archive_check.py"), "--out", str(destination)]
            first = subprocess.run(cmd, capture_output=True, text=True)
            self.assertEqual(first.returncode, 0, first.stderr)
            before = {p.name: p.read_bytes() for p in destination.iterdir()}
            malformed = root / "malformed.json"
            malformed.write_bytes(b"{}")
            second = subprocess.run([*cmd, "--tables", str(malformed)], capture_output=True, text=True)
            self.assertEqual(second.returncode, 1)
            self.assertIn("STOP записи", second.stderr)
            self.assertEqual({p.name: p.read_bytes() for p in destination.iterdir()}, before)

    def test_pinned_input_tamper(self):
        real_git = check.from_git

        def changed_git(repo, *args):
            data = real_git(repo, *args)
            return data + b"\n" if args == ("show", f"{check.SNAPSHOT}:{check.ARCHIVE}") else data

        with patch.object(check, "from_git", side_effect=changed_git), self.assertRaisesRegex(ValueError, "SHA-256"):
            check.pinned_inputs(self.root)


if __name__ == "__main__":
    unittest.main(verbosity=2)
