import sys
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import adapter
import experiment
import journal
import report
import run


ROOT = Path(__file__).resolve().parents[5]


class FullControls(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.current, cls.old = {}, {}
        cls.results = {}
        for model in run.MODELS:
            cls.results[model], cls.current[model] = experiment.execute(model)
            _, cls.old[model] = experiment.execute(model, baseline=True)
        cls.diagnostics = run.audit_rejections(cls.current, cls.old)

    def test_calendar_and_three_quantity_bound_dependencies(self):
        for model, quantities in (("C", [0, 0, 0]), ("E", [79, 46, 70])):
            result = self.results[model]
            self.assertEqual((result["status"], result["decisions"], result["transitions"], result["last_common"]),
                             ("OK", 12, 252, "2020-12-30"))
            self.assertEqual([x["quantity"] for x in result["dependencies"]], quantities)
            self.assertEqual([x["applied"] for x in result["dependencies"]], [bool(q) for q in quantities])
            self.assertEqual([x["date"] for x in result["dependencies"]], ["2020-01-08", "2020-06-05", "2020-12-07"])
            self.assertEqual(len(self.current[model].rows), 264)
        self.assertEqual(self.current["C"].rows[0]["request"]["account"]["cash_micro"], 100_000_000_000)

    def test_nav_and_money_control_on_all_sessions(self):
        for m in run.MODELS:
            a = list(report.account_rows(self.current[m].rows))
            self.assertEqual((len(a), a[0]["date"], a[-1]["date"]), (253, "2019-12-31", "2020-12-30"))
            self.assertTrue(all(x["nav_micro"] == sum(x[k] for k in report.BALANCES[:-1]) for x in a))
            if m == "C":
                self.assertEqual({(x["cash_micro"], x["nav_micro"]) for x in a}, {(100_000_000_000,) * 2})
                self.assertTrue(all(x["stock_micro"] == x["pending_micro"] == x["rights_micro"] == 0 for x in a))

    def test_baseline_changes_first_package_and_accounting_components(self):
        result = report.changes(self.current["E"].rows, self.old["E"].rows)
        first = result["first_changed_decision"]
        self.assertEqual(first["signal"], "2020-01-31")
        self.assertEqual(first["changed_orders"], {
            "SYN.000": {"with_events": 1, "without_events": 0},
            "SYN.004": {"with_events": 0, "without_events": -1},
        })
        self.assertEqual(result["delta_balance"]["nav_micro"], 92_489_381)
        self.assertEqual([result["delta_flows"][k] for k in ("price_micro", "earned_micro", "cost_micro")],
                         [-1_390_000, 93_930_000, 50_619])
        self.assertIsNone(report.changes(self.current["C"].rows, self.old["C"].rows)["first_changed_decision"])

    def test_amount_payment_and_last_year_right(self):
        e = self.current["E"]
        items = list(report.event_rows(e.rows, e.example.days))
        self.assertEqual([x["earned_micro"] for x in items], [27_650_000, 35_880_000, 29_400_000])
        self.assertEqual([x["first_model_spend"] for x in items], ["2020-01-16", "2020-07-14", "UNKNOWN"])
        self.assertEqual(items[2]["model_payment_close"], "AFTER_HORIZON")
        self.assertEqual(report.balances(self.results["E"]["account"])["rights_micro"], 74_400_000)
        self.assertEqual({x["planned"] for x in self.results["E"]["account"]["rights"]}, {"2021-01-08"})

    def test_early_payment_changes_opening_cash_but_not_nav(self):
        example = report.payment_example(self.current["E"].rows)
        self.assertEqual((example["scheduled_open_cash_micro"], example["hypothetical_open_cash_micro"]),
                         (21_008_449_345, 21_044_329_345))
        self.assertEqual(example["scheduled_signal_nav_micro"], example["hypothetical_signal_nav_micro"])
        self.assertEqual(example["scheduled_eod_rights_micro"] - example["hypothetical_eod_rights_micro"], 35_880_000)

    def test_queue_releases_existing_sale_once(self):
        records = [r for r in self.current["E"].rows if r["kind"] == "session"]
        sale, fill = next((r, x) for r in records for x in r["response"]["market"]["fills"] if x["filled"] < 0)
        release = experiment.session(records, fill["release"])
        key = (fill["security_id"], sale["date"])
        before = release["request"]["account"]["unsettled"]
        after = release["response"]["advance"]["account"]["unsettled"]
        self.assertIn(key, [(r["security_id"], r["origin"]) for r in before])
        self.assertNotIn(key, [(r["security_id"], r["origin"]) for r in after])

    def test_one_day_advance_contract_and_no_double_posting(self):
        e = self.current["E"]
        row = experiment.session(e.rows, "2020-01-08")
        out = row["response"]
        request = {**deepcopy(row["request"]), "op": "advance", "days": list(e.example.days),
                   "income": deepcopy(out["income"]), "market": deepcopy(out["market"])}
        prior = deepcopy(request)
        self.assertEqual(adapter.process(request), out["advance"])
        self.assertEqual(request, prior)
        request["account"] = out["advance"]["account"]
        result = adapter.process(request)
        self.assertEqual((result["status"], result["issues"][0]["key"]), ("STOP", "date"))

    def test_complete_replays_are_compared_per_model(self):
        for model, trial in self.current.items():
            unchanged, duplicate = experiment.execute(model)
            result = journal.verify_two(model, trial.windows, trial.rows, self.results[model]["journal_sha256"],
                                        duplicate.rows, unchanged["journal_sha256"])
            self.assertEqual((result["status"], result["records_per_path"], result["transitions"]), ("OK", 264, 252))
        e = self.current["E"]
        invalid = journal.verify_journal("C", e.windows, e.rows, self.results["E"]["journal_sha256"])
        self.assertEqual(invalid["status"], "STOP")

    def test_missing_event_in_both_resealed_journals(self):
        outcome = self.diagnostics["same_omitted_event"]
        self.assertEqual(outcome["status_by_path"], ["STOP", "STOP"])
        self.assertTrue(outcome["matching_resealed_tips"])
        self.assertEqual((outcome["old_verifier_both"], outcome["last_common"]), ("OK", "2020-01-07"))
        self.assertEqual(outcome["issues"][0]["key"], "journal/C/2020-01-08/joint")

    def test_missing_session_in_both_resealed_journals(self):
        outcome = self.diagnostics["same_omitted_session"]
        self.assertEqual((outcome["status"], outcome["last_common"]), ("STOP", "2020-01-07"))
        self.assertTrue(outcome["matching_resealed_tips"])
        self.assertIn("последовательностью окон", outcome["issues"][0]["reason"])

    def test_one_forged_confirmation_passes_old_hash_but_fails_joint_check(self):
        outcome = self.diagnostics["forged_confirmation"]
        self.assertEqual((outcome["status"], outcome["old_verifier"], outcome["last_common"]),
                         ("STOP", "OK", "2020-01-07"))
        self.assertEqual(outcome["issues"][0]["key"], "journal/E/2020-01-08/prices/quantity")

    def test_replay_checks_ordinary_rights_output(self):
        e = self.current["E"]
        modified = deepcopy(e.rows)
        row = experiment.session(modified, "2020-01-02")
        row["response"]["income"]["diagnostics"].append({"key": "other", "status": "UNKNOWN"})
        modified, tip = journal.rehash(modified)
        self.assertEqual(adapter.base().walker().verify_journal("E", e.windows, modified, tip)["status"], "OK")
        result = journal.verify_journal("E", e.windows, modified, tip)
        self.assertEqual((result["status"], result["issues"][0]["key"], result["last_common"]),
                         ("STOP", "journal/E/2020-01-02/rights", "2019-12-31"))

    def test_future_change_leaves_earlier_journal_intact(self):
        outcome = self.diagnostics["isolated_future"]
        self.assertEqual((outcome["status"], outcome["cutoff"], outcome["same_records"]), ("OK", "2020-05-29", 108))
        self.assertGreater(outcome["difference_at_close_micro"], 0)

    def test_live_first_refusal_has_no_later_session_and_records_previous_cash(self):
        last_good = experiment.session(self.current["E"].rows, "2020-01-07")["response"]["advance"]["account"]
        for fault in run.FAULTS:
            with self.subTest(fault=fault):
                result = self.diagnostics[fault]
                self.assertEqual((result["last_common"], result["dependencies"], result["account"], result["last_saved_kind"]),
                                 ("2020-01-07", [], last_good, "stop"))
                self.assertEqual(result["last_call"][1], "2020-01-08")
        self.assertEqual(self.diagnostics["decline_actions"]["last_call"], ["prepare_actions", "2020-01-08"])
        self.assertEqual(self.diagnostics["decline_prices"]["status"], "UNKNOWN")
        self.assertEqual(self.diagnostics["decline_prices"]["issues"],
                         [{"key": "joint/2020-01-08/close", "reason": "Нет согласованной цены"}])
        self.assertEqual(self.diagnostics["decline_prices"]["last_call"], ["prepare_prices", "2020-01-08"])
        self.assertEqual(self.diagnostics["confirm_quantity"]["last_call"], ["prepare_prices", "2020-01-08"])
        self.assertEqual(self.diagnostics["save_error"]["last_call"], ["close", "2020-01-08"])

    def test_original_slice_absence_duplicates_and_keys(self):
        branches = {
            "missing_event": ("actions", "UNKNOWN", "Отсутствует исходная строка события или цены"),
            "missing_price": ("prices", "UNKNOWN", "Отсутствует исходная строка события или цены"),
            "duplicate_event": ("actions", "STOP", "Дубликат исходной строки события или цены"),
            "duplicate_price": ("prices", "STOP", "Дубликат исходной строки события или цены"),
            "event_key_conflict": ("actions", "STOP", "Исходная строка привязана к другой дате или сигналу"),
            "price_key_conflict": ("prices", "STOP", "Исходная строка привязана к другой дате или сигналу"),
        }
        for model in run.MODELS:
            last_good = experiment.session(self.current[model].rows, "2020-01-07")["response"]["advance"]["account"]
            for fault, (side, status, reason) in branches.items():
                with self.subTest(model=model, fault=fault):
                    result, fixture = experiment.execute(model, fault=fault)
                    self.assertEqual((result["status"], result["last_common"], result["account"], result["dependencies"]),
                                     (status, "2020-01-07", last_good, []))
                    self.assertEqual(result["issues"], [{"key": f"joint/2020-01-08/SYN.001/{side}/original", "reason": reason}])
                    self.assertEqual([call for call in fixture.calls if call[1] >= "2020-01-08"], [["inputs", "2020-01-08"]])
                    self.assertEqual(fixture.rows[-1]["kind"], "stop")

    def test_missing_source_price_and_other_conflicts(self):
        unknown = ("source_price_missing", "source_price_empty", "source_price_none", "source_price_unknown")
        conflict = ("source_price_changed", "source_price_missing_other_conflict")
        key = "joint/2020-01-08/SYN.001/prices/original"
        for model in run.MODELS:
            last_good = experiment.session(self.current[model].rows, "2020-01-07")["response"]["advance"]["account"]
            for fault in (*unknown, *conflict):
                with self.subTest(model=model, fault=fault):
                    result, fixture = experiment.execute(model, fault=fault)
                    status = "UNKNOWN" if fault in unknown else "STOP"
                    issue = {"key": key + "/source_close_usd", "reason": "Отсутствует исходная цена"} if fault in unknown else {
                        "key": key, "reason": "Подменена исходная строка"}
                    self.assertEqual((result["status"], result["last_common"], result["account"], result["dependencies"]),
                                     (status, "2020-01-07", last_good, []))
                    self.assertEqual(result["issues"], [issue])
                    self.assertEqual([call for call in fixture.calls if call[1] >= "2020-01-08"], [["inputs", "2020-01-08"]])
                    self.assertEqual(fixture.rows[-1]["kind"], "stop")


class StageFirstFailure(unittest.TestCase):
    def test_declined_decision_save_never_reads_prices(self):
        trial = experiment.Fixture("E")
        def save(row):
            if row["kind"] == "decision":
                raise OSError("журнал недоступен")
            trial.save(row)
        outcome = adapter.drive("E", trial.windows, trial.at_signal, trial.at_session, trial.decision, trial.rights,
                                trial.close, trial.prepare_actions, trial.prepare_prices, save)
        self.assertEqual((outcome["status"], outcome["transitions"], outcome["dependencies"]), ("STOP", 0, []))
        self.assertFalse(any(name == "inputs" for name, _ in trial.calls))

    def test_abstention_at_zero_cannot_be_confirmed_as_applied(self):
        trial = experiment.Fixture("C")
        def price(data, pair, quantity):
            result = trial.prepare_prices(data, pair, quantity)
            result["applied"] = True
            return result
        outcome = adapter.drive("C", trial.windows, trial.at_signal, trial.at_session, trial.decision, trial.rights,
                                trial.close, trial.prepare_actions, price, trial.save)
        self.assertEqual((outcome["status"], outcome["last_common"]), ("STOP", "2020-01-07"))
        self.assertEqual(outcome["issues"][0]["key"], "joint/2020-01-08/SYN.001/prices/applied")

    def test_mismatch_in_used_price_stops_before_save(self):
        trial = experiment.Fixture("E")
        def close(request):
            result = trial.close(request)
            if request["date"] == trial.first:
                result["prices_cents"]["SYN.001"] += 1
            return result
        outcome = adapter.drive("E", trial.windows, trial.at_signal, trial.at_session, trial.decision, trial.rights,
                                close, trial.prepare_actions, trial.prepare_prices, trial.save)
        self.assertEqual((outcome["status"], outcome["last_common"], outcome["dependencies"]), ("STOP", "2020-01-07", []))
        self.assertEqual(outcome["issues"][0]["key"], "joint/2020-01-08/SYN.001/price")

    def test_rejects_non_synthetic_security_without_requesting_session(self):
        trial = experiment.Fixture("E")
        def marks(signal):
            value = trial.at_signal(signal)
            value["marks_cents"]["EXTERNAL.0123"] = 1
            return value
        outcome = adapter.drive("E", trial.windows, marks, trial.at_session, trial.decision, trial.rights,
                                trial.close, trial.prepare_actions, trial.prepare_prices, trial.save)
        self.assertEqual(outcome["status"], "STOP")
        self.assertEqual([name for name, _ in trial.calls], ["at_signal"])

    def test_input_hashes_fail_closed(self):
        pins, problem = run.verify_inputs(ROOT)
        self.assertIsNone(problem)
        path = next(iter(pins))
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            self.assertEqual(run.verify_inputs(root)[1]["status"], "UNKNOWN")
            changed = root / path
            changed.parent.mkdir(parents=True)
            changed.write_bytes(b"changed")
            self.assertEqual(run.verify_inputs(root)[1]["status"], "STOP")


if __name__ == "__main__":
    unittest.main()
