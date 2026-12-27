"""Авторские проверки передачи одного сигнала и точной математики R81"""

from copy import deepcopy
from fractions import Fraction
from hashlib import sha256
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch


sys.path.insert(0, str(Path(__file__).resolve().parent))

from adapter import ROUND, START_CASH, YEARS, process, r59, r59_account, schedule
from run import audit_signal, covariance_diagnostics, decision_request, exact_rank, example_runs, json_input, task_request


class AdapterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cases = json_input(ROUND / "shared/artificial.json")

    def request(self, case=1, model="M", op="prepare"):
        return decision_request(deepcopy(self.cases[case - 1]), model, op)

    def staged(self, case=1):
        prepare = self.request(case)
        return task_request(prepare, process(prepare), self.cases[case - 1]["document"])

    def refused(self, result, status, key):
        self.assertEqual(set(result), {"status", "issues"})
        self.assertEqual(result["status"], status, result)
        self.assertIn(key, result["issues"][0]["key"])
        self.assertTrue(result["issues"][0]["reason"])

    def test_examples_are_ordered_and_identical_in_purchase_logic(self):
        examples, refused, amounts = example_runs(self.cases)
        expected = [(i, model, op) for i in (1, 2) for model in ("H", "B", "M")
                    for op in (("prepare", "stage", "packet") if model == "M" else ("prepare", "packet"))]
        self.assertEqual([(row["case"], row["model"], row["op"]) for row in examples], expected)
        self.assertEqual(len(refused), 11)
        for row in amounts:
            key = row["case"]
            self.assertEqual(row["before_micro"], 315_094_500 if key == 1 else 105_031_500)
            self.assertEqual(row["after_micro"], 315_094_500 if key == 1 else 94_528_350)
            if key == 2:
                self.assertEqual(Fraction(row["factor"]), Fraction(100_000_000, 105_031_500))
                self.assertEqual(row["remaining_micro"], 5_471_650)
                self.assertEqual(row["reserve_with_pending_micro"], row["after_micro"])

    def test_prepare_preserves_forecast_order_and_wire_shapes(self):
        for model in ("H", "B", "M"):
            with self.subTest(model=model):
                request = self.request(case=2, model=model)
                request["active"].reverse()
                frozen = deepcopy(request)
                response = process(request)
                outside = self.cases[1]["ids"][-1]
                order = request["active"] + [outside]
                self.assertEqual([row["security_id"] for row in response["holdings"]], order)
                self.assertEqual([row["security_id"] for row in response["quotes"]], order)
                self.assertEqual(response["quotes"][-1]["active"], "0")
                self.assertEqual(response["quotes"][0]["signal_at_utc"], "2019-01-31T23:00:00+00:00")
                self.assertEqual("next_session" in response["quotes"][0], model != "M")
                self.assertEqual(response["state"]["settled_usd"], "100")
                self.assertEqual(response["state"]["unsettled_usd"], "0")
                self.assertEqual(response["state"]["rights_usd"], "2")
                self.assertEqual(response["state"]["nav_usd"], "222")
                self.assertEqual(request, frozen)

    def test_initial_accounts_for_all_starts_and_books(self):
        for year in YEARS:
            signal = f"{int(year) - 1}-12-31"
            slot = schedule()[year, signal]
            for model in ("H", "B", "M"):
                with self.subTest(year=year, model=model):
                    request = dict(self.request(model=model), year=year, signal=signal, date=signal,
                                   next_session=slot["next_session"])
                    request["account"]["date"] = signal
                    prepared = process(request)
                    self.assertEqual(prepared["status"], "OK")
                    if model == "M":
                        forecast = dict(self.cases[0]["document"], signal=signal)
                        task = task_request(request, prepared, forecast)
                        with TemporaryDirectory() as directory:
                            self.assertEqual(process(task, Path(directory) / "stage")["status"], "OK")
                            task["state"]["settled_usd"] = task["state"]["nav_usd"] = "99999"
                            self.refused(process(task, Path(directory) / "false"), "STOP", "state")
                            self.assertFalse((Path(directory) / "false").exists())

                    sid = request["active"][0]
                    account = request["account"]
                    account.update(stock={sid: 1}, marks_cents={sid: 1000}, cash_micro=START_CASH - 10_000_000)
                    self.refused(process(request), "STOP", "account")

    def test_account_rejects_mismatched_nav_and_only_causal_amounts(self):
        request = self.request(2)
        sid = request["active"][0]
        request["marks_cents"][sid] += 1
        self.refused(process(request), "STOP", sid)
        request["marks_cents"][sid] -= 1
        request["account"]["nav_micro"] += 1
        self.refused(process(request), "STOP", "nav_micro")
        request["account"]["nav_micro"] -= 1
        request["account"]["rights"][0]["origin"] = "2019-02-01"
        self.refused(process(request), "STOP", "rights")
        request["account"]["rights"][0]["origin"] = "2017-12-30"
        self.refused(process(request), "STOP", "rights")
        request["account"]["rights"][0]["origin"] = "2019-01-25"
        request["account"]["rights"][0]["planned"] = None
        self.refused(process(request), "UNKNOWN", "rights")
        request["account"]["rights"][0]["planned"] = "2021-01-02"
        self.refused(process(request), "STOP", "rights")
        request["account"]["rights"][0]["planned"] = "OUTSIDE"
        self.assertEqual(process(request)["state"]["rights_usd"], "2")

    def test_context_blocks_cross_year_and_future_fields(self):
        request = self.request(2)
        self.refused(process(dict(request, year="2020")), "STOP", "signal")
        self.refused(process(dict(request, synthetic=1)), "STOP", "synthetic")
        self.refused(process(dict(request, signal="2019-02-01")), "STOP", "date")
        self.refused(process(dict(request, next_session="2019-03-01")), "STOP", "next_session")
        self.refused(process(dict(request, future_marks_cents=request["marks_cents"])), "STOP", "request")
        del request["marks_cents"][request["active"][1]]
        self.refused(process(request), "UNKNOWN", "marks_cents")

    def test_calendar_allows_known_future_dates_but_only_own_start(self):
        request = self.request(2)
        later = dict(year="2019", date="2019-02-01", trading="1", settlement="1", signal="0")
        self.assertEqual(process(dict(request, calendar=[later])), process(request))
        self.refused(process(dict(request, calendar=[later, later])), "STOP", "calendar")
        self.refused(process(dict(request, calendar=[dict(later, year="2020")])), "STOP", "calendar")

    def test_one_factor_for_two_buys_and_pending_revenues(self):
        request = self.request(2, op="packet")
        first, second = request["active"][:2]
        request["targets"][first]["shares"] = 10
        request["targets"][second]["shares"] = 8
        response = process(request)
        self.assertEqual(response["status"], "OK")
        self.assertEqual([row["change"] for row in response["orders"]], [4, 4, -10])
        self.assertEqual(response["reserve_micro"], 84_025_200)
        self.assertEqual([row["limit_cents"] for row in response["orders"]], [1050, 1050, 950])
        self.assertEqual([row["required_exit"] for row in response["orders"]], [False, False, True])
        account = request["account"]
        account["unsettled"] = [dict(security_id=first, origin="2019-01-30", release="OUTSIDE",
                                    amount_micro=400_000_000)]
        account["nav_micro"] += 400_000_000
        self.assertEqual(process(request), response)

    def test_limits_round_to_whole_cents(self):
        request = self.request(2, op="packet")
        first, outside = request["active"][0], self.cases[1]["ids"][-1]
        request["marks_cents"][first] = request["account"]["marks_cents"][first] = 1001
        request["marks_cents"][outside] = request["account"]["marks_cents"][outside] = 1001
        request["account"]["nav_micro"] += 120_000
        response = process(request)
        self.assertEqual([row["limit_cents"] for row in response["orders"]], [1051, 951])
        self.assertEqual(response["reserve_micro"], 94_618_377)

    def test_packet_does_not_infer_lots(self):
        request = self.request(2, op="packet")
        first, outside = request["active"][0], self.cases[1]["ids"][-1]
        del request["targets"][first]
        self.refused(process(request), "UNKNOWN", first)
        request["targets"][first] = dict(shares=5, rule="UNKNOWN")
        self.refused(process(request), "UNKNOWN", first)
        request["targets"][first] = dict(shares=True, rule="CELL")
        self.refused(process(request), "STOP", first)
        request["targets"][first] = dict(shares=5, rule="CELL")
        request["targets"][outside]["shares"] = 1
        self.refused(process(request), "STOP", outside)

    def test_stage_matches_r59_wire_and_preserves_no_proof(self):
        for case in (1, 2):
            with TemporaryDirectory() as directory:
                work = Path(directory) / "task"
                request = self.staged(case)
                response = process(request, work)
                legacy = {key: value for key, value in request.items() if key not in {"year", "signal", "synthetic"}}
                _, _, files, plan = r59.stage_input(legacy)
                self.assertEqual(response, dict(status="OK", argv=list(r59.COMMAND), cwd=".", files=plan["files"]))
                for name, value in files.items():
                    self.assertEqual((work / name).read_bytes(), value)
                    self.assertEqual(response["files"][name], sha256(value).hexdigest())
                self.assertEqual((work / "plan.json").read_bytes(), r59.json_bytes(plan))
                self.assertNotIn(str(work), json.dumps(response))
                self.assertFalse((work / "evidence").exists())
                self.refused(process(dict(request, op="verify"), work), "UNKNOWN", "certificates.json")
                self.refused(process(dict(request, op="verify", targets={}), work), "STOP", "request")

    def test_stage_rejects_late_training_wrong_mark_and_bad_hash_before_writing(self):
        with TemporaryDirectory() as directory:
            work = Path(directory) / "task"
            request = self.staged(2)
            signal = request["signal"]
            future = deepcopy(request)
            future["forecast"]["last_train_exit"] = signal
            self.refused(process(future, work), "STOP", signal)
            mark = deepcopy(request)
            mark["quotes"][0]["mark_usd"] = "10.01"
            self.refused(process(mark, work), "STOP", signal)
            bad_hash = deepcopy(request)
            bad_hash["matrix_sha256"]["once"] = "0" * 64
            self.refused(process(bad_hash, work), "STOP", "once")
            self.assertFalse(work.exists())

    def test_stage_leaves_no_partial_files_after_a_write_failure(self):
        def partial_write(work, files, plan, key):
            work.mkdir()
            (work / "state.csv").write_bytes(files["state.csv"])
            raise OSError("ошибка записи в пробе")

        request = self.staged()
        with TemporaryDirectory() as directory:
            root = Path(directory)
            work = root / "task"
            with patch.object(r59, "stage", side_effect=partial_write):
                self.refused(process(request, work), "STOP", "work")
            self.assertEqual(list(root.iterdir()), [])
            self.assertEqual(process(request, work)["status"], "OK")
            self.assertEqual(list(root.iterdir()), [work])

    def test_stage_preserves_nonlexical_forecast_order_in_legacy_task(self):
        request = self.request(2)
        request["active"].reverse()
        forecast = deepcopy(self.cases[1]["document"])
        forecast["ids"].reverse()
        for row in forecast["ranks"]:
            row.reverse()
        forecast["forecasts"]["history"].reverse()
        staged = task_request(request, process(request), forecast)
        with TemporaryDirectory() as directory:
            work = Path(directory) / "task"
            self.assertEqual(process(staged, work)["status"], "OK")
            loaded = r59_account.load_account(work)
            self.assertEqual(list(loaded.active), request["active"])
            self.refused(process(dict(staged, op="verify"), work), "UNKNOWN", "certificates.json")
            wrong = deepcopy(staged)
            wrong["quotes"].reverse()
            self.refused(process(wrong, Path(directory) / "wrong"), "STOP", "quotes")

    def test_verify_rejects_swapped_code_or_manifest_before_proof(self):
        request = self.staged()
        with TemporaryDirectory() as directory:
            for file in ("solver/scenarios.py", "plan.json"):
                with self.subTest(file=file):
                    work = Path(directory) / Path(file).stem
                    self.assertEqual(process(request, work)["status"], "OK")
                    path = work / file
                    if file == "plan.json":
                        plan = json_input(path)
                        plan["request_sha256"] = "0" * 64
                        path.write_bytes(r59.json_bytes(plan))
                    else:
                        path.write_text("# подмена байтов для отрицательной пробы\n", encoding="utf-8")
                    self.refused(process(dict(request, op="verify"), work), "STOP", file)
        unavailable_imports = {"search", "solve", "future"}
        self.assertFalse(any(name.startswith(r59.__package__) and name.rsplit(".", 1)[-1] in unavailable_imports
                             for name in sys.modules))


class ExactMatrixTests(unittest.TestCase):
    def test_rank_eliminates_using_updated_row(self):
        self.assertEqual(exact_rank([[1, 1, 0], [1, 1, 1], [0, 0, 1]]), 2)
        self.assertEqual(exact_rank([[0, 2, 1], [1, 0, 0], [0, 0, 1]]), 3)

    def test_minors_full_rank_and_leading_zero_with_higher_rank(self):
        self.assertEqual(covariance_diagnostics([[0., 0.], [1., 0.], [0., 1.]]), (2, [1, 1]))
        self.assertEqual(covariance_diagnostics([[0., 0.], [0., 1.], [0., 2.]]), (1, [0, 0]))
        tiny = 2 ** -90
        self.assertEqual(covariance_diagnostics([[0., 0.], [1., 1.], [0., tiny]]), (2, [1, 1]))

    def test_history_is_local_and_hash_mismatch_stops_certification(self):
        snapshots = json_input(ROUND / "shared/signals_2021.json")
        signal, later = list(snapshots)[:2]
        record = snapshots[signal]["history"]
        result = audit_signal("2021", signal, record)
        self.assertEqual([row["rank"] for row in result], [16, 16])
        snapshots[later] = object()
        self.assertEqual(audit_signal("2021", signal, snapshots[signal]["history"]), result)
        tampered = deepcopy(record)
        tampered["matrix_sha256"]["separate"] = "f" * 64
        stopped, healthy = audit_signal("2021", signal, tampered)
        self.assertEqual((stopped["status"], stopped["rank"], healthy["status"]), ("STOP", "", "OK"))


if __name__ == "__main__":
    unittest.main()
