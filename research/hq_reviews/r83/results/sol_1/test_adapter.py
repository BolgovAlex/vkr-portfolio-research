"""Авторские проверки изоляции и границ пакета Sol 1"""

from copy import deepcopy
from fractions import Fraction
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch


sys.path.insert(0, str(Path(__file__).resolve().parent))

from adapter import ROOT, SYNTHETIC_CODES, process, r82
from experiments import cash_probes, experiments, order_values, prepare_request, sample, task_request, with_cash
from feed import select
from run import R81, R82, YEARS, hash_json, read_json, select_query, static_report


class StaticFeedTests(unittest.TestCase):
    def query(self, year="2021", signal="2021-08-31"):
        schedule = r82.schedule()[year, signal]
        return select_query(schedule, ROOT / R81 / "shared" / f"signals_{year}.json")

    def test_select_does_not_read_data_or_keep_other_payload(self):
        query = self.query()
        other = self.query("2019", "2019-01-31")
        before = deepcopy(query)
        with patch.object(Path, "open", side_effect=AssertionError("доступ к пути из select")):
            answer = select(query)
            second = select(other)
            again = select(query)
        self.assertEqual(answer, again)
        self.assertEqual(second["payload"], other["snapshot"])
        self.assertEqual(query, before)
        self.assertEqual(set(answer), {"status", "year", "signal", "date", "active", "payload"})
        self.assertEqual(answer["payload"], query["snapshot"])
        answer["payload"]["forecast"]["ids"].reverse()
        self.assertEqual(query, before)

    def test_24_physical_cuts_24_reversed_calls_and_error_keys(self):
        rows, checks = static_report(ROOT)
        self.assertEqual((len(rows), len(checks)), (24, 24))
        self.assertTrue(all(row["stream"] == "M" and len(row["payload_sha256"]) == 64 for row in rows))
        self.assertEqual({row["year"] for row in rows}, set(YEARS))
        for year in YEARS:
            selected = [row for row in checks if row["year"] == year]
            self.assertEqual([row["future_signals_removed"] for row in selected], list(range(11, -1, -1)))
            for row in selected:
                self.assertEqual((row["cut_status"], row["reordered_status"], row["bad_key_status"]), ("OK", "OK", "STOP"))
                self.assertEqual(row["key"], f"{year}/{row['signal']}/date")
        example = self.query()
        row = next(row for row in rows if row["signal"] == "2021-08-31")
        self.assertEqual((row["payload_sha256"], row["active_sha256"]),
                         (hash_json(example["snapshot"]), hash_json(example["active"])))

    def test_wrong_date_window_model_and_active_order_stop_with_only_issues(self):
        request = self.query()
        cases = (dict(request, date="2021-09-01"), dict(request, model="B"),
                 dict(request, schedule=dict(request["schedule"], year="2019")),
                 dict(request, active=request["active"][::-1]),
                 dict(request, schedule=dict(request["schedule"], next_session=request["signal"])),
                 dict(request, year="2020"))
        for bad in cases:
            with self.subTest(bad=[field for field in bad if bad[field] != request[field]]):
                result = select(bad)
                self.assertEqual(result["status"], "STOP")
                self.assertEqual(set(result), {"status", "issues"})
                self.assertTrue(result["issues"][0]["key"])

    def test_history_content_and_both_hashes_are_checked(self):
        for failure in ("future", "other_method", "once", "separate", "rank"):
            query = self.query()
            snapshot = query["snapshot"]
            forecast = snapshot["forecast"]
            if failure == "future":
                forecast["last_train_exit"] = query["signal"]
            elif failure == "other_method":
                forecast["forecasts"]["boosted_market"] = forecast["forecasts"]["history"]
            elif failure == "rank":
                original = forecast["ranks"][0][0]
                forecast["ranks"][0][0] = 0.12345 if original != 0.12345 else 0.23456
            else:
                snapshot["matrix_sha256"][failure] = "0" * 64
            result = select(query)
            self.assertEqual(set(result), {"status", "issues"})
            self.assertEqual(result["status"], "STOP")
            if failure in ("once", "separate"):
                self.assertTrue(result["issues"][0]["key"].endswith(failure))


class SyntheticTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fixtures = {year: read_json(ROOT / R82 / "shared" / f"synthetic_{year}.json") for year in YEARS}
        cls.rows, cls.intervals, cls.cash, cls.exits = experiments(list(cls.fixtures.values()))

    def request(self, year="2021", model="M"):
        request, codes, signal = sample(self.fixtures[year], model)
        return with_cash(request, 150_000_000), codes, signal

    def test_only_approved_synthetic_codes_and_true_label_are_admitted(self):
        expected = {sid for fixture in self.fixtures.values() for row in fixture["signals"].values() for sid in row["marks_cents"]}
        self.assertEqual(SYNTHETIC_CODES, expected)
        request, _, _ = self.request()
        baseline = process(request)
        altered = deepcopy(request)
        altered["marks_cents"]["CUSIP.ZZ0000018"] = 1000
        self.assertEqual(process(altered)["status"], "STOP")
        for value in (False, None, "true", 1):
            self.assertEqual(process(dict(request, synthetic=value))["status"], "STOP")
        self.assertEqual(process(request), baseline)

    def test_all_price_dependencies_with_and_without_fields(self):
        expected = {"active_zero_prepare": "UNKNOWN", "active_zero_buy": "UNKNOWN", "active_zero_no_change": "OK",
                    "outside_held_prepare": "UNKNOWN", "outside_held_exit": "UNKNOWN",
                    "outside_unheld_prepare": "OK", "outside_unheld_packet": "OK"}
        for year in YEARS:
            for case, status in expected.items():
                rows = [row for row in self.rows if row["year"] == year and row["case"] == case]
                self.assertEqual([(row["condition"], row["status"]) for row in rows],
                                 [("mark_present", "OK"), ("mark_missing", status)])
                if status == "UNKNOWN":
                    self.assertEqual(rows[1]["last_confirmed"], rows[1]["signal"])
                    self.assertIn("/marks_cents/", rows[1]["key"])

    def test_unconfirmed_zero_target_does_not_allow_missing_mark(self):
        request, (a, _, _), _ = self.request()
        request["marks_cents"].pop(a)
        request["targets"][a] = dict(rule="UNKNOWN", shares=0)
        result = process(request)
        self.assertEqual(result["status"], "UNKNOWN")
        self.assertIn("/targets/", result["issues"][0]["key"])
        request["targets"].pop(a)
        self.assertEqual(process(request)["status"], "UNKNOWN")

    def test_normal_requests_retain_r82_reserve_and_wire_for_all_books(self):
        for year in YEARS:
            for model in ("H", "B", "M"):
                request, _, _ = self.request(year, model)
                for req in (request, prepare_request(request)):
                    self.assertEqual(process(req), r82.process(req))

    def test_previous_exit_can_block_next_prepare_without_discarding_its_closed_state(self):
        for evidence in self.exits:
            self.assertLess(evidence["original_close"], evidence["next_signal"])
            self.assertEqual(evidence["last_confirmed"], evidence["next_signal"])
            sid = evidence["outgoing_order"]["security_id"]
            self.assertEqual(evidence["refused_exit_decision_account"]["stock"][sid], 2)
            self.assertNotIn(sid, evidence["cleared_decision_account"]["stock"])
            self.assertIn(sid, self.fixtures[evidence["year"]]["signals"][evidence["next_signal"]]["active"])
            rows = [row for row in self.rows if row["year"] == evidence["year"] and row["case"] == "previous_exit"]
            self.assertEqual([row["status"] for row in rows], ["UNKNOWN", "STOP", "OK"])
            self.assertEqual([row["last_confirmed"] for row in rows], [evidence["next_signal"], evidence["next_signal"], ""])

    def test_all_cash_intervals_against_packet_and_fraction_formula(self):
        request, codes, _ = self.request()
        total = self.cash["reserve_full_micro"]
        starts = [row["low_micro"] for row in self.intervals]
        self.assertEqual(starts, [0, 19_962_654, 29_943_981, 39_925_308, 59_887_961, 79_850_615,
                                  89_831_942, 99_813_269, 119_775_922])
        self.assertIsNone(self.intervals[-1]["high_micro"])
        for i, row in enumerate(self.intervals[:-1]):
            self.assertEqual(row["high_micro"] + 1, starts[i + 1])
        for start in starts:
            for amount in (start - 1, start, start + 1):
                result = process(with_cash(request, amount))
                if amount < 0:
                    self.assertEqual(result["status"], "STOP")
                    continue
                actual = order_values(result, codes)
                factor = min(Fraction(amount, total), 1)
                self.assertEqual((actual["buy_a"], actual["buy_b"], actual["sale"]), (int(4 * factor), int(6 * factor), -2))
        self.assertEqual(len([row for row in self.rows if row["case"].startswith("cash_break_")]), 27)

    def test_close_cash_error_and_manual_target_have_different_effects(self):
        compared = self.cash["comparison"]
        self.assertEqual(self.cash["min_addition_micro"], 11)
        self.assertEqual(self.cash["simultaneous_change_micro"], 59_887_961)
        self.assertEqual(self.cash["reserve_full_micro"], 119_775_922)
        self.assertEqual([(row["buy_a"], row["buy_b"], row["sale"]) for row in compared.values()],
                         [(1, 2, -2), (2, 3, -2), (2, 2, -2)])
        self.assertEqual(compared["close_payment_wrongly_spendable"]["reserve_micro"]
                         - compared["close_payment_excluded"]["reserve_micro"], 23_467_038)

    def test_stage_and_verify_are_bound_to_approved_r82_program(self):
        request, _, _ = self.request()
        prepared = process(prepare_request(request))
        task = task_request(request, prepared, self.fixtures["2021"]["template"])
        with TemporaryDirectory() as directory:
            work = Path(directory) / "task"
            stage = process(task, work)
            self.assertEqual(stage["status"], "OK")
            self.assertEqual(stage["cwd"], ".")
            self.assertTrue(all(not Path(name).is_absolute() for name in stage["files"]))
            self.assertFalse((work / "evidence").exists())
            self.assertEqual(process(dict(task, op="verify"), work)["status"], "UNKNOWN")
            (work / "solver/scenarios.py").write_text("# подмена байтов для теста\n", encoding="utf-8")
            self.assertEqual(process(dict(task, op="verify"), work)["status"], "STOP")
            changed = deepcopy(task)
            changed["forecast"]["ids"][0] = "CUSIP.ZZ0000018"
            denied = process(changed, Path(directory) / "wrong")
            self.assertEqual(denied["status"], "STOP")
            self.assertIn("/forecast/ids", denied["issues"][0]["key"])
            self.assertFalse((Path(directory) / "wrong").exists())
        self.assertFalse(any(name.startswith(r82.r59.__package__) and name.rsplit(".", 1)[-1] in {"search", "future", "solve"}
                             for name in sys.modules))

    def test_operations_do_not_read_prices_or_forecast_sources(self):
        request, codes, _ = self.request()
        original = Path.read_bytes

        def no_observations(path):
            if path.name.startswith("signals_") or path.name == "marks.csv" and "/shared/" in str(path):
                raise AssertionError(f"обращение к наблюдениям {path.name}")
            return original(path)

        with patch.object(Path, "read_bytes", no_observations):
            rows, intervals, detail = cash_probes(request, codes)
            prepared = process(prepare_request(request))
        self.assertEqual((len(rows), len(intervals), detail["reserve_full_micro"]), (30, 9, 119_775_922))
        self.assertEqual(prepared["status"], "OK")


if __name__ == "__main__":
    unittest.main()
