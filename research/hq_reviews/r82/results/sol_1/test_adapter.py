"""Авторские проверки изоляции сигналов, резерва и файлов задачи R82"""

import csv
from copy import deepcopy
from decimal import Decimal
from fractions import Fraction
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest


sys.path.insert(0, str(Path(__file__).resolve().parent))

from adapter import ROOT, ROUND, START_CASH, YEARS, calendar_for, pinned_read, process, r59, r59_account, scenarios, schedule
from signals import audit_matrices, pair_statistics, read_json, signal_snapshot
from synthetic import MODEL_NAMES, calendar_fixture, decision_request, full_reserve, synthetic_runs, task_request


class SignalTests(unittest.TestCase):
    def paths(self, year):
        return ROOT / ROUND.parent / "r81/shared" / f"signals_{year}.json", ROOT / ROUND / "shared/marks.csv"

    def test_calendar_keeps_two_separate_starts_with_full_windows(self):
        for year in YEARS:
            rows = calendar_for(year)
            trading = [row for row in rows if row["trading"] == "1"]
            self.assertEqual(len(trading), 253)
            self.assertTrue(all(row["year"] == year for row in rows))
            selected = [value for (y, _), value in schedule().items() if y == year]
            self.assertEqual(len(selected), 12)
            self.assertEqual(selected[0]["signal"], f"{int(year)-1}-12-31")
            self.assertEqual(selected[-1]["end"], f"{year}-12-31")
        self.assertEqual(schedule()["2021", "2021-08-31"]["replaced"], "1")
        self.assertEqual(calendar_for("2020"), [])

    def test_physical_cut_keeps_dated_outputs_with_full_calendar(self):
        for year, signal in (("2019", "2019-09-30"), ("2021", "2021-08-31")):
            forecast_path, marks_path = self.paths(year)
            full = signal_snapshot(year, signal, forecast_path, marks_path)
            as_of = {day: row for day, row in read_json(forecast_path).items() if day <= signal}
            calendar = calendar_for(year)
            with TemporaryDirectory() as directory:
                year_file, mark_file = Path(directory) / "forecast.json", Path(directory) / "marks.csv"
                year_file.write_text(json.dumps(as_of), encoding="utf-8")
                with marks_path.open(newline="") as source, mark_file.open("w", newline="") as dest:
                    reader = csv.DictReader(source)
                    writer = csv.DictWriter(dest, list(reader.fieldnames or ()))
                    writer.writeheader()
                    writer.writerows(row for row in reader if row["year"] == year and row["signal"] <= signal)
                self.assertLess(mark_file.stat().st_size, marks_path.stat().st_size)
                self.assertLess(year_file.stat().st_size, forecast_path.stat().st_size)
                cutoff = signal_snapshot(year, signal, year_file, mark_file)
            self.assertEqual(cutoff, full)
            self.assertEqual(cutoff["status"], "OK")
            self.assertEqual(audit_matrices(year, signal, cutoff), audit_matrices(year, signal, full))
            self.assertEqual(calendar_for(year), calendar)

    def test_signal_issuance_preserves_missing_prior_marks(self):
        for year, signal, missing in (("2019", "2019-11-29", 3), ("2021", "2021-06-30", 2)):
            snapshot = signal_snapshot(year, signal, *self.paths(year))
            self.assertEqual(snapshot["status"], "OK")
            expected = snapshot["forecast"]["ids"]
            self.assertEqual([row["security_id"] for row in snapshot["marks"] if row["ordinal"]], expected)
            holes = [row for row in snapshot["marks"] if row["status"] == "UNKNOWN"]
            self.assertEqual(len(holes), missing)
            self.assertTrue(all(row["depends_if"] == "HELD_POSITIVE_ON_SIGNAL" and not row["cents"] for row in holes))

    def test_static_signal_refuses_future_training_and_changed_active_order(self):
        year, signal = "2021", "2021-08-31"
        forecast_path, marks_path = self.paths(year)
        source = read_json(forecast_path)
        with TemporaryDirectory() as directory:
            task = Path(directory) / "signal.json"
            changed = deepcopy(source[signal])
            changed["history"]["forecast"]["last_train_exit"] = signal
            task.write_text(json.dumps({signal: changed}), encoding="utf-8")
            self.assertEqual(signal_snapshot(year, signal, task, marks_path)["status"], "STOP")
            changed = deepcopy(source[signal])
            changed["history"]["forecast"]["ids"].reverse()
            task.write_text(json.dumps({signal: changed}), encoding="utf-8")
            stopped = signal_snapshot(year, signal, task, marks_path)
            self.assertEqual(stopped["status"], "STOP")
            self.assertIn("порядок", stopped["issues"][0]["reason"])

    def test_ordinal_or_data_hash_is_not_replaced_by_zero(self):
        year, signal = "2019", "2019-09-30"
        complete = signal_snapshot(year, signal, *self.paths(year))
        tampered = deepcopy(complete)
        tampered["matrix_sha256"]["once"] = "0" * 64
        checks, rows, _ = audit_matrices(year, signal, tampered)
        self.assertEqual([row["status"] for row in checks], ["OK", "STOP"])
        self.assertEqual(len(rows), 240)
        self.assertEqual({row["mode"] for row in rows}, {"separate"})

    def test_pair_benchmark_matches_1_over_60_variance_of_basis_points(self):
        year, signal = "2019", "2019-09-30"
        snapshot = signal_snapshot(year, signal, *self.paths(year))
        checks, rows, peaks = audit_matrices(year, signal, snapshot)
        self.assertTrue(all(check["status"] == "OK" for check in checks))
        self.assertEqual(len(rows), 480)
        peak = max(peaks, key=lambda row: row[0])[1]
        forecast = snapshot["forecast"]
        names, matrices = scenarios.build(forecast, signal, forecast["ids"])
        i, j = names.index(peak["source"]), names.index(peak["destination"])
        delta = [100 * (Fraction(row[j]) - Fraction(row[i])) for row in matrices[peak["mode"]]]
        mean = sum(delta) / 60
        variance = sum((x - mean) ** 2 for x in delta) / 60
        self.assertEqual(variance, 10_000 * Fraction(peak["variance_delta"]))
        self.assertEqual(Fraction(peak["variance_no_cov"]) - 2 * Fraction(peak["covariance"]),
                         Fraction(peak["variance_delta"]))
        self.assertEqual(Decimal(peak["sd_delta_bp"]).quantize(Decimal("0.0000000001")), Decimal("-8.6017906866"))

    def test_pair_stddev_is_symmetric_and_covariance_has_correct_sign(self):
        var, cov = Fraction(4, 100), Fraction(2, 100)
        for coupling in (cov, -cov):
            rows, peak = pair_statistics([[var, coupling], [coupling, var]], ("first", "second"), {})
            self.assertIsNotNone(peak)
            self.assertEqual([row["source"] for row in rows], ["first", "second"])
            self.assertEqual(rows[0]["sd_bp"], rows[1]["sd_bp"])
            self.assertEqual(rows[0]["sd_no_cov_bp"], rows[1]["sd_no_cov_bp"])
            self.assertEqual(Decimal(rows[0]["sd_delta_bp"]) < 0, coupling > 0)


class SyntheticTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.inputs = {year: read_json(ROOT / ROUND / "shared" / f"synthetic_{year}.json") for year in YEARS}
        cls.packets, cls.orders, cls.stages, cls.probes = synthetic_runs(list(cls.inputs.values()))

    def request(self, year="2021", slot=1, model="M", op="prepare"):
        fixture = self.inputs[year]
        signal = sorted(fixture["signals"])[slot - 1]
        return decision_request(fixture, calendar_fixture(fixture), signal, model, op)

    def stage_request(self, year="2021", slot=1):
        prep = self.request(year, slot)
        return task_request(prep, process(prep), self.inputs[year]["template"])

    def test_72_packets_have_expected_totals_and_exact_account_timing(self):
        self.assertEqual((len(self.packets), len(self.orders), len(self.stages)), (72, 1218, 24))
        for year in YEARS:
            for model in MODEL_NAMES:
                rows = [row for row in self.packets if row["year"] == year and row["model"] == model]
                self.assertEqual(len(rows), 12)
                self.assertEqual(sum(row["buy_shares"] for row in rows), 312)
                self.assertEqual(sum(row["sell_shares"] for row in rows), 176)
                self.assertEqual(sum(row["required_exits"] for row in rows), 11)
                self.assertTrue(all(row["reserve_micro"] <= row["cash_micro"] for row in rows))
                self.assertEqual(rows[0]["nav_micro"], START_CASH)
                self.assertEqual(rows[1]["rights_micro"], 4_000_000)
        self.assertTrue(all(row["verify_status"] == "UNKNOWN" and row["files"] == 14 for row in self.stages))

    def test_scope_and_calendar_fail_before_operation(self):
        request = self.request(slot=2)
        standard = process(request)
        no_calendar = {name: value for name, value in request.items() if name != "calendar"}
        self.assertEqual(process(no_calendar), standard)
        self.assertEqual(process(dict(request, calendar=request["calendar"][:-1]))["status"], "UNKNOWN")
        self.assertEqual(process(dict(request, calendar=calendar_for("2019")))["status"], "STOP")
        self.assertEqual(process(dict(request, year="2020"))["status"], "STOP")
        self.assertEqual(process(dict(request, date=request["next_session"]))["status"], "STOP")
        self.assertEqual(process(dict(request, prices_cents=request["marks_cents"]))["status"], "STOP")
        packet = self.request(slot=2, op="packet")
        staged = self.stage_request(slot=2)
        with TemporaryDirectory() as directory:
            for row in (request, packet, staged, dict(staged, op="verify")):
                self.assertEqual(process(dict(row, synthetic=False), Path(directory) / "task")["status"], "STOP")
            self.assertEqual(list(Path(directory).iterdir()), [])

    def test_positive_initial_position_fails_even_with_balanced_nav(self):
        for year in YEARS:
            for model in MODEL_NAMES:
                request = self.request(year, model=model)
                sid = request["active"][0]
                request["account"].update(stock={sid: 1}, marks_cents={sid: 1000}, cash_micro=START_CASH - 10_000_000)
                answer = process(request)
                self.assertEqual(answer["status"], "STOP")
                self.assertIn("начальный счет", answer["issues"][0]["reason"])

    def test_cash_boundary_preserves_all_sales_and_distinguishes_exit_refusal(self):
        for row in self.probes:
            at, below = row["bounds"]
            self.assertEqual((at["cash_micro"], at["reserve_micro"], at["buy_shares"]), (168_050_400, 168_050_400, 16))
            self.assertEqual((below["cash_micro"], below["reserve_micro"], below["buy_shares"]), (168_050_399, 157_547_250, 15))
            self.assertEqual(at["sell_shares"], below["sell_shares"])
            self.assertEqual(row["outgoing_order"]["change"], -1)
            self.assertEqual(row["retained_if_refused"], 1)
            self.assertEqual(row["refusal_close_cents"], 949)
            self.assertEqual(row["missing_confirmation"]["status"], "UNKNOWN")
            self.assertEqual(row["confirmed_refusal"]["status"], "STOP")
            self.assertEqual(row["confirmed_sale"]["status"], "OK")
            self.assertEqual(row["missing_mark"]["with_positive_position"]["status"], "UNKNOWN")
            self.assertEqual(row["missing_mark"]["with_zero_position"]["status"], "OK")
            self.assertEqual(row["first_exit_dependency"]["date"], row["source_close"])
            self.assertLess(row["last_confirmed"], row["source_close"])
            self.assertLess(row["source_close"], row["next_signal"])

    def test_one_factor_is_used_for_two_separate_buy_orders(self):
        request = self.request(slot=2, op="packet")
        account = request["account"]
        first, last = request["active"][0], request["active"][-1]
        request["targets"] = deepcopy(request["targets"])
        request["targets"][first]["shares"] = account["stock"][first] + 8
        request["targets"][last]["shares"] = 8
        account["nav_micro"] += 100_000_000 - account["cash_micro"]
        account["cash_micro"] = 100_000_000
        response = process(request)
        self.assertEqual(response["status"], "OK")
        self.assertEqual({row["security_id"]: row["change"] for row in response["orders"] if row["change"] > 0},
                         {first: 4, last: 4})
        self.assertEqual(response["reserve_micro"], 84_025_200)
        self.assertEqual([row["change"] for row in response["orders"] if row["required_exit"]], [-1])

    def test_pending_sale_is_not_used_for_purchase_reserve(self):
        request = self.request(slot=2, op="packet")
        account = request["account"]
        amount = full_reserve(request) - 1
        account["nav_micro"] += amount - account["cash_micro"]
        account["cash_micro"] = amount
        baseline = process(request)
        sid = request["active"][0]
        account["unsettled"] = [dict(security_id=sid, origin=request["signal"], release=request["next_session"],
                                     amount_micro=400_000_000)]
        account["nav_micro"] += 400_000_000
        self.assertEqual(process(request), baseline)
        self.assertEqual(sum(row["change"] for row in baseline["orders"] if row["change"] > 0), 15)

    def test_stage_preserves_rotated_order_and_checks_sealed_task(self):
        task = self.stage_request(slot=3)
        self.assertNotEqual(task["forecast"]["ids"], sorted(task["forecast"]["ids"]))
        with TemporaryDirectory() as directory:
            work = Path(directory) / "task"
            response = process(task, work)
            self.assertEqual(response["status"], "OK")
            self.assertEqual(response["cwd"], ".")
            self.assertFalse(any(Path(name).is_absolute() for name in response["files"]))
            self.assertEqual(list(r59_account.load_account(work).active), task["forecast"]["ids"])
            self.assertFalse((work / "evidence").exists())
            verify = dict(task, op="verify")
            self.assertEqual(process(verify, work)["status"], "UNKNOWN")
            (work / "solver/scenarios.py").write_text("# подмена байтов для проверки\n", encoding="utf-8")
            self.assertEqual(process(verify, work)["status"], "STOP")

    def test_stage_rejects_relabelled_signal_and_unchanged_hash_after_rank_swap(self):
        task = self.stage_request(slot=2)
        with TemporaryDirectory() as directory:
            work = Path(directory) / "task"
            early = deepcopy(task)
            early["forecast"]["last_train_exit"] = early["signal"]
            self.assertEqual(process(early, work)["status"], "STOP")
            self.assertEqual(process(dict(task, date="2021-02-26"), work)["status"], "STOP")
            reordered = deepcopy(task)
            first = reordered["forecast"]["ranks"][0]
            first[0], first[1] = first[1], first[0]
            self.assertNotEqual(first, task["forecast"]["ranks"][0])
            self.assertEqual(process(reordered, work)["status"], "STOP")
            self.assertFalse(work.exists())
        self.assertFalse(any(name.startswith(r59.__package__) and name.rsplit(".", 1)[-1] in {"search", "future", "solve"}
                             for name in sys.modules))

    def test_dependency_hash_refuses_substitution(self):
        path = ROUND / "shared/schedule.csv"
        stock = pinned_read(path)
        with TemporaryDirectory() as directory:
            root = Path(directory)
            (root / path).parent.mkdir(parents=True)
            (root / path).write_bytes(stock)
            self.assertEqual(pinned_read(path, root), stock)
            (root / path).write_bytes(stock + b"\n")
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                pinned_read(path, root)


if __name__ == "__main__":
    unittest.main()
