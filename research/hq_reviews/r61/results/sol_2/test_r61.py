from copy import deepcopy
import csv
from fractions import Fraction
import json
from pathlib import Path
from shutil import copyfile
import sys
from tempfile import TemporaryDirectory
from types import ModuleType
import unittest
from unittest.mock import patch


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
sys.path.insert(0, str(HERE))

import adapter
from run import GateData, PILOT, pilot_checks, read_csv, read_json, real_gates, rewrite, run
from synthetic_test import (
    DAYS, END, PAYMENT, RELEASE, SALE, SECOND, SCOPE, START, T2, FixtureData, FixtureSolver,
    cash_control, full_control, simulate, slots, stops_control,
)


class RoutingTests(unittest.TestCase):
    def test_isolated_adapters_ignore_plain_module_names(self):
        shadow_adapter, shadow_journal = ModuleType("adapter"), ModuleType("journal")
        adapter.components.cache_clear()
        try:
            with patch.dict(sys.modules, {"adapter": shadow_adapter, "journal": shadow_journal}):
                used = adapter.components()
                self.assertIs(sys.modules["adapter"], shadow_adapter)
                self.assertIs(sys.modules["journal"], shadow_journal)
                self.assertIs(used.journal.canonical, used.walk.canonical)
                self.assertNotEqual(used.walk.__name__, used.decision.__name__)
                self.assertTrue(used.walk.__file__.endswith("/r59/results/sol_2/adapter.py"))
                self.assertTrue(used.decision.__file__.endswith("/r60/results/sol_2/adapter.py"))
        finally:
            adapter.components.cache_clear()

    def test_closed_real_slots_do_not_call_any_handler(self):
        with TemporaryDirectory() as temp:
            states = real_gates(ROOT, Path(temp))
            for path, state in states.items():
                self.assertEqual((state["status"], state["slots"]), ("STOP", 36))
                self.assertEqual(state["issues"][0]["key"], f"{path}/H/2019-12-31/decision")
                self.assertEqual([state[k] for k in ("decision_calls", "session_calls", "execute_calls")], [0, 0, 0])

    def test_rejects_foreign_data_and_slots_before_access(self):
        with TemporaryDirectory() as temp:
            work = Path(temp)
            data, calls = GateData("zero"), []
            result = adapter.run_path("nominal", slots("nominal"), data, calls.append, work / "bad_data")
            self.assertEqual(result["status"], "STOP")
            self.assertEqual(result["issues"][0]["key"], "nominal/path")
            self.assertEqual(data.calls, [])
            own, wrong = GateData("nominal"), slots("zero")
            initial = deepcopy(wrong)
            result = adapter.run_path("nominal", wrong, own, calls.append, work / "bad_slots")
            self.assertEqual(result["status"], "STOP")
            self.assertEqual(own.calls, [])
            self.assertEqual(calls, [])
            self.assertEqual(wrong, initial)

    def test_output_is_exclusive_including_dangling_link(self):
        with TemporaryDirectory() as temp:
            home = Path(temp)
            existing = home / "out"
            existing.mkdir()
            (existing / "own").write_text("keep", encoding="utf-8")
            link = home / "link"
            link.symlink_to(home / "missing")
            data = GateData("nominal")
            for path in (existing, link):
                blocked = adapter.run_path("nominal", slots("nominal"), data, None, path)
                self.assertEqual(blocked["status"], "STOP")
                self.assertEqual(blocked["issues"][0]["key"], "nominal/out")
            self.assertEqual(data.calls, [])
            self.assertEqual((existing / "own").read_text(encoding="utf-8"), "keep")
            self.assertFalse((home / "missing").exists())

    def test_absent_executor_preserves_prepared_ticket_and_stops_before_prices(self):
        used = adapter.components()
        data, solver = FixtureData("nominal", None), FixtureSolver(used.decision)
        with TemporaryDirectory() as temp:
            dest = Path(temp).resolve() / "out"
            with patch.object(used.decision, "bridge_module", lambda: solver):
                result = adapter.run_path("nominal", slots("nominal"), data, None, dest)
            self.assertEqual(result["status"], "STOP")
            self.assertEqual(result["last_common"], START)
            self.assertEqual(result["issues"][0]["key"], f"nominal/H/{START}/execute")
            self.assertEqual(solver.calls, [("stage", "H", START)])
            self.assertEqual(data.session_calls, [])
            self.assertEqual(len(list(used.journal.read_journal(dest / "tickets.jsonl"))), 1)
            self.assertEqual((dest / "receipts.jsonl").read_bytes(), b"")


class FullPathTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        work = TemporaryDirectory()
        cls.addClassCleanup(work.cleanup)
        cls.root = Path(work.name).resolve()
        cls.zero = cls.root / "zero"
        cls.nominal = cls.root / "nominal"
        cls.z_stats, cls.z_rows = full_control(cls.zero, "zero")
        assert not cls.nominal.exists()
        cls.n_stats, cls.n_rows = full_control(cls.nominal, "nominal")

    def test_full_independent_passes_equal_through_all_ledgers(self):
        answer = adapter.compare_paths(self.nominal, self.zero)
        self.assertTrue(answer["equal"])
        self.assertEqual(answer["files_compared"], 12)
        self.assertEqual(answer["first_difference"], None)
        self.assertTrue(all(c["same_bytes"] for c in answer["checks"].values()))
        for info in (self.n_stats, self.z_stats):
            self.assertEqual((info["scope"], info["windows"], info["sessions_per_book"]), (SCOPE, 12, 252))
            self.assertEqual((info["journal_decisions"], info["journal_sessions"]), (36, 756))
            self.assertEqual(info["custody"]["tickets"]["rows"], 36)
            self.assertEqual(info["custody"]["receipts"]["rows"], 36)
            self.assertEqual(info["last_common"], END)
        self.assertEqual(self.n_stats["canonical_hashes"], self.z_stats["canonical_hashes"])
        self.assertNotEqual(self.n_stats["first_ticket_and_receipt"]["ticket"]["task_id"],
                            self.z_stats["first_ticket_and_receipt"]["ticket"]["task_id"])

    def test_settlement_and_rights_entries_reconcile(self):
        stages = cash_control(self.n_rows)["stages"]
        self.assertEqual(stages["sold"]["date"], SALE)
        self.assertEqual(stages["sold"]["rights_micro"], 20_000_000)
        self.assertEqual(stages["paid"]["date"], PAYMENT)
        self.assertEqual(stages["paid"]["nav_micro"], stages["sold"]["nav_micro"])
        self.assertEqual(stages["settled_t2"]["date"], T2)
        self.assertEqual(stages["settled_t2"]["pending_micro"], 4_007_597_360)
        self.assertEqual(stages["released"]["date"], RELEASE)
        self.assertEqual(stages["released"]["cash_micro"], 100_025_997_240)

    def test_single_different_terminal_row(self):
        changed = self.root / "one_row"
        result, _, _ = simulate(changed, "zero", fault="one_row")
        self.assertEqual(result["status"], "OK")
        answer = adapter.compare_paths(self.nominal, changed)
        self.assertFalse(answer["equal"])
        self.assertEqual([k for k, v in answer["files"].items() if not v["same_bytes"]], ["B/daily.csv"])
        first = answer["first_difference"]
        self.assertEqual((first["date"], first["model"], first["row"]), (END, "B", 253))
        delta = Fraction(first["zero"]["archive_nav_usd"]) - Fraction(first["nominal"]["archive_nav_usd"])
        self.assertEqual(delta, Fraction(23, 100))
        self.assertTrue(all(a["same_bytes"] for a in answer["checks"].values()))

    def test_json_representation_alone_changes_sidecar_bytes(self):
        sample = self.zero / "rights.json"
        stored = sample.read_bytes()
        try:
            sample.write_text(json.dumps(json.loads(stored), separators=(",", ":")), encoding="utf-8")
            result = adapter.compare_paths(self.nominal, self.zero)
        finally:
            sample.write_bytes(stored)
        self.assertEqual(result["status"], "OK")
        self.assertFalse(result["equal"])
        self.assertFalse(result["checks"]["rights"]["same_bytes"])
        self.assertEqual(result["first_difference"]["file"], "rights.json")

    def test_mid_day_keeps_only_the_known_book_and_previous_common_date(self):
        reports = [stops_control(self.root / f"day_{path}", path, source, "mid_day")
                   for path, source in (("nominal", self.n_rows), ("zero", self.z_rows))]
        self.assertEqual(reports[0]["partial_accounts"], reports[1]["partial_accounts"])
        for report in reports:
            self.assertEqual((report["status"], report["last_common"]), ("UNKNOWN", SECOND))
            self.assertEqual(report["failed_call"]["model"], "B")
            self.assertEqual(report["partial_accounts"]["H"]["nav_micro"], 100_025_997_240)
            self.assertEqual(report["partial_accounts"]["H"]["date"], SALE)

    def test_rejected_second_decision_precedes_new_prices(self):
        result = stops_control(self.root / "stopped_decision", "nominal", self.n_rows, "decision_stop")
        self.assertEqual((result["status"], result["last_common"]), ("STOP", SECOND))
        self.assertEqual(result["partial_accounts"], {})
        self.assertTrue(result["issues"][0]["key"].endswith("/synthetic_inputs"))
        self.assertEqual(result["decision_phase"], "inputs")
        withheld = adapter.compare_paths(self.root / "stopped_decision", self.zero)
        self.assertEqual((withheld["status"], withheld["files_compared"]), ("STOP", 0))


class PilotTests(unittest.TestCase):
    def setUp(self):
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.source = ROOT / PILOT

    def copy(self):
        dest = self.root / "copy"
        for model in adapter.MODELS:
            (dest / model).mkdir(parents=True)
            for name in adapter.KEY_FIELDS:
                relative = f"{model}/{name}.csv"
                copyfile(self.source / relative, dest / relative)
        return dest

    def test_archived_copy_and_format_variations(self):
        result = pilot_checks(ROOT, self.root)
        copy, forms = result["copy"], result["format_only"]
        self.assertEqual((copy["status"], copy["files_compared"], copy["matched_rows"]), ("OK", 12, 303))
        self.assertEqual(forms["matched_daily_through"], "2020-02-03")
        self.assertEqual(forms["representation"]["numeric_cells"], 1)
        self.assertEqual(forms["representation"]["headers"], ["H/signals.csv"])
        self.assertGreater(forms["representation"]["csv_rows"], 0)
        self.assertEqual(result["missing_file"]["status"], "UNKNOWN")

    def test_value_key_sign_and_missing_row_stop_at_first_boundary(self):
        errors = pilot_checks(ROOT, self.root)["substitutions"]
        self.assertEqual({name: row["status"] for name, row in errors.items()},
                         dict.fromkeys(("nav_cent", "order", "fill_sign", "missing_session"), "STOP"))
        nav = errors["nav_cent"]
        self.assertEqual(nav["first_difference"]["field"], "archive_nav_usd")
        self.assertEqual(nav["first_difference"]["date"], "2020-02-03")
        self.assertEqual(nav["matched_daily_through"], "2020-01-31")
        self.assertEqual(errors["order"]["first_difference"]["date"], "2019-12-31")
        self.assertEqual(errors["fill_sign"]["first_difference"]["field"], "archived_fill")
        self.assertEqual(errors["missing_session"]["matched_daily_through"], "2020-01-02")

    def test_blank_limit_differs_from_zero(self):
        home = self.copy()

        def fake(header, rows):
            i = header.index("limit_usd")
            next(r for r in rows if r[i] == "")[i] = "0"

        rewrite(home / "H/signals.csv", fake)
        result = adapter.compare_pilot(home, self.source)
        self.assertEqual(result["status"], "STOP")
        self.assertEqual(result["first_difference"]["field"], "limit_usd")
        self.assertEqual(result["first_difference"]["pilot"], "")

    def test_header_order_is_part_of_the_contract(self):
        home = self.copy()
        rewrite(home / "H/fills.csv", lambda header, rows: header.reverse())
        result = adapter.compare_pilot(home, self.source)
        self.assertEqual(result["status"], "STOP")
        self.assertEqual(result["issues"][0]["key"], "path/H/fills.csv/header")

    def append_tail(self, file, name, dates, *, return_to_prefix=False):
        header, rows = read_csv(file)
        date_index = header.index("date" if name == "daily" else "signal")
        money = "archive_nav_usd" if name == "daily" else next(k for k in header if k.endswith("_usd"))
        money_index = header.index(money)
        with file.open("a", encoding="utf-8", newline="") as out:
            writer = csv.writer(out, lineterminator="\n")
            for when in dates:
                row = rows[-1].copy()
                row[date_index] = when
                row[money_index] = "неизвестная сумма"
                writer.writerow(row)
            if return_to_prefix:
                row = rows[-1].copy()
                row[money_index] = "1"
                writer.writerow(row)
        return len(rows) + len(dates) + int(return_to_prefix)

    def test_rows_after_prefix_are_outside_comparison(self):
        home = self.copy()
        for name in adapter.KEY_FIELDS:
            self.append_tail(home / f"H/{name}.csv", name, ("2020-02-04", "2020-03-02"))
        result = adapter.compare_pilot(home, self.source)
        self.assertEqual((result["status"], result["matched_rows"]), ("OK", 303))

    def test_return_inside_window_after_later_date_stops_all_four_tables(self):
        home = self.copy()
        for name in adapter.KEY_FIELDS:
            relative = f"H/{name}.csv"
            dates = ("2020-02-04",) if name == "daily" else ("2020-02-04", "2020-03-02")
            row = self.append_tail(home / relative, name, dates, return_to_prefix=True)
            for side, folders in (("path", (home, self.source)), ("pilot", (self.source, home))):
                with self.subTest(table=name, side=side):
                    result = adapter.compare_pilot(*folders)
                    self.assertEqual(result["status"], "STOP")
                    self.assertEqual(result["issues"][0]["key"], f"{side}/{relative}/row/{row}")
            copyfile(self.source / relative, home / relative)

    def test_invalid_date_after_cutoff_is_rejected(self):
        home = self.copy()
        relative = "H/daily.csv"
        row = self.append_tail(home / relative, "daily", ("2020-02-04", "2020-02-30"))
        result = adapter.compare_pilot(home, self.source)
        self.assertEqual(result["status"], "STOP")
        self.assertEqual(result["issues"][0]["key"], f"path/{relative}/row/{row}")


class ReproductionTests(unittest.TestCase):
    def test_run_repeats_compact_files_and_preserves_input_unknown(self):
        with TemporaryDirectory() as temp:
            home = Path(temp)
            repeat = home / "repeat"
            self.assertEqual(run(ROOT, repeat), 0)
            expected = HERE / "output"
            self.assertEqual({f.name: f.read_bytes() for f in expected.iterdir()},
                             {f.name: f.read_bytes() for f in repeat.iterdir()})
            state = read_json(repeat / "status.json")
            self.assertEqual(state["solver_invocations"], 0)
            self.assertEqual(state["annual_slots"]["used"], 0)
            self.assertEqual(state["synthetic_sessions_per_book"], len(DAYS))
            missing = home / "missing"
            self.assertEqual(run(home, missing), 2)
            self.assertEqual(read_json(missing / "status.json")["status"], "UNKNOWN")


if __name__ == "__main__":
    unittest.main(verbosity=2)
