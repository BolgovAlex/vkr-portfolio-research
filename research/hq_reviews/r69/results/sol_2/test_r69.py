import sys
import tempfile
import unittest
from contextlib import ExitStack
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import adapter
import experiment
import journal
import report
import run


ROOT = Path(__file__).resolve().parents[5]


class LockedSource(unittest.TestCase):
    def test_public_signatures_and_calendar(self):
        manifest = adapter.pinned_manifest()
        self.assertEqual((manifest["status"], len(manifest["signals"]), len(manifest["sessions"]), len(manifest["cases"])),
                         ("NOT_GRANTED", 12, 252, 3))
        with patch.object(adapter, "_drive_bound", side_effect=AssertionError("drive called on market")):
            rows = run.check_market_inputs()
        self.assertEqual((len(rows), sum(bool(r["pair_sha256"]) for r in rows)), (528, 6))
        for path in ("nominal", "zero"):
            group = [r for r in rows if r["path"] == path]
            self.assertEqual(sum(r["kind"] == "signal" for r in group), 12)
            self.assertEqual(sum(r["kind"] == "session" for r in group), 252)

    def test_integrity_of_pins_checked_before_parsing(self):
        with tempfile.TemporaryDirectory() as temp:
            file = Path(temp) / "slices.json"
            for status, content in (("UNKNOWN", None), ("STOP", b"[]")):
                if content is not None:
                    file.write_bytes(content)
                with self.assertRaises(adapter.legacy().Rejected) as context:
                    adapter._read_pins(file, adapter.SLICES_SHA)
                self.assertEqual(context.exception.answer["status"], status)

    def test_role_hashes_distinguish_missing_and_changed_input(self):
        pins, error = run.verify_inputs(ROOT)
        self.assertIsNone(error)
        key = next(iter(pins))
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            self.assertEqual(run.verify_inputs(root)[1]["status"], "UNKNOWN")
            file = root / key
            file.parent.mkdir(parents=True)
            file.write_bytes(b"changed")
            self.assertEqual(run.verify_inputs(root)[1]["status"], "STOP")

    def test_incomplete_calendar_rejected_before_fetching_source(self):
        f = experiment.Fixture("E")
        fail = adapter._drive_bound(f.pins, "E", f.source.windows[:-1], f.at_signal, f.inputs,
                                     None, None, None, None, None, f.save)
        self.assertEqual((fail["status"], fail["issues"][0]["key"], f.calls), ("STOP", "slices.json/calendar", []))

    def test_missing_original_price_is_unknown_before_passing_quantity(self):
        f = experiment.Fixture("E")
        signal = f.source.windows[0]["signal"]
        actions, prices, pair = f.source.inputs(signal, f.first)
        next(r for r in prices["closes"] if r["security_id"] == pair["security_id"]).pop("source_close_usd")
        with self.assertRaises(adapter.legacy().Rejected) as context:
            adapter.validate_inputs(f.pins, signal, f.first, (actions, prices, pair))
        answer = context.exception.answer
        self.assertEqual(answer["status"], "UNKNOWN")
        self.assertTrue(answer["issues"][0]["key"].endswith("/source_close_usd"))


class FullControls(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.answers, cls.current, cls.second, cls.repeated = {}, {}, {}, {}
        for m in run.MODELS:
            cls.answers[m], cls.current[m] = experiment.execute(m)
            cls.second[m], cls.repeated[m] = experiment.execute(m)
        cls.diagnostics = run.negative_checks(cls.current, cls.repeated)

    def test_full_journals_have_two_distinct_copies_per_model(self):
        for m in run.MODELS:
            a, b = self.current[m], self.repeated[m]
            self.assertIsNot(a.rows, b.rows)
            self.assertEqual(a.rows, b.rows)
            result = journal._verify_two_bound(a.pins, m, a.source.windows, a.rows, self.answers[m]["journal_sha256"],
                                               b.rows, self.second[m]["journal_sha256"])
            self.assertEqual((result["status"], result["common_records"], result["last_common"]), ("OK", 264, "2020-12-30"))
            self.assertEqual((self.answers[m]["decisions"], self.answers[m]["transitions"]), (12, 252))

    def test_journal_verifier_calls_no_trade_processors_or_feed(self):
        f = self.current["E"]
        tip = self.answers["E"]["journal_sha256"]
        decision = journal.api.load("decision_contract", "r64/results/sol_1/adapter.py")
        with ExitStack() as patches:
            for module in (journal.api.legacy(), journal.api.bridge(), decision,
                           journal.api.load("right_terms", "r58/results/sol_3/adapter.py"),
                           journal.api.load("close_terms", "r58/results/sol_4/adapter.py")):
                patches.enter_context(patch.object(module, "process", side_effect=AssertionError("trade processor called")))
            for method in ("decide", "capital_ratio", "share_targets", "package"):
                patches.enter_context(patch.object(decision.policy, method,
                                                   side_effect=AssertionError("decision recomputed by verifier")))
            for method in ("inputs", "at_signal"):
                patches.enter_context(patch.object(journal.api.feed_module().Feed, method,
                                                   side_effect=AssertionError("feed requested by verifier")))
            result = journal._verify_two_bound(f.pins, "E", f.source.windows, f.rows, tip, deepcopy(f.rows), tip)
        self.assertEqual(result["status"], "OK")

    def test_no_source_paths_or_confirmations_forwarded_to_accounting(self):
        f = self.current["E"]
        raw = experiment.session(f.rows, f.first)["response"]
        self.assertEqual(len(raw["source"]), 3)
        self.assertEqual(raw["joint"]["dependency"]["quantity"], 79)
        self.assertNotIn("joint", raw["advance"])
        self.assertNotIn("source", raw["advance"])

    def test_c_money_and_queues_are_unchanged_every_day(self):
        rows = list(report.reconciliations(self.current["C"].rows))
        self.assertEqual(len(rows), 253)
        for row in rows:
            self.assertEqual(row["after_cash_micro"], 100_000_000_000)
            self.assertEqual(row["after_nav_micro"], row["after_cash_micro"])
            self.assertEqual((row["after_equity_micro"], row["after_pending_micro"], row["after_rights_micro"]), (0, 0, 0))
        self.assertTrue(all(not dep["applied"] and dep["quantity"] == 0 for dep in self.answers["C"]["dependencies"]))

    def test_window_transfers_and_joint_stock(self):
        f = self.current["E"]
        rows = list(report.reconciliations(f.rows))
        self.assertEqual((sum(r["phase"] == "WINDOW_OPEN" for r in rows), sum(r["phase"] == "JOINT" for r in rows)), (12, 3))
        self.assertEqual([r["quantity_before_joint"] for r in rows if r["phase"] == "JOINT"], [79, 46, 70])
        self.assertTrue(all(r["quantity_before_joint"] == r["quantity_after_joint"] for r in rows if r["phase"] == "JOINT"))
        prior = experiment.session(f.rows, "2020-02-28")["response"]["advance"]["account"]
        signal = next(r for r in f.rows if r["kind"] == "decision" and r["signal"] == "2020-02-28")
        next_session = experiment.session(f.rows, "2020-03-02")
        self.assertEqual(signal["request"]["account"], prior)
        self.assertEqual(next_session["request"]["account"], prior)

    def test_right_after_exit_is_credited_at_close_and_usable_next_open(self):
        e = self.current["E"]
        payments = report.payments(e.rows)
        claim = next(r for r in payments if r["origin"] == "2020-02-03" and r["after_exit"])
        self.assertEqual((claim["prior_quantity"], claim["final_quantity"], claim["amount_micro"]), (47, 0, 23_500_000))
        self.assertEqual((claim["calculated_payment_close"], claim["first_usable_open"]), ("2020-02-05", "2020-02-06"))
        first = payments[0]
        self.assertEqual((first["amount_micro"], first["calculated_payment_close"], first["first_usable_open"]),
                         (27_650_000, "2020-01-15", "2020-01-16"))
        closing = self.answers["E"]["account"]["rights"]
        self.assertEqual(sum(x["amount_micro"] for x in closing), 74_400_000)

    def test_e_year_and_maximum_cash_and_nav_gaps(self):
        e, c = [list(report.reconciliations(self.current[m].rows)) for m in ("E", "C")]
        summary = report.year(e)
        self.assertEqual(tuple(summary[k] for k in ("price_micro", "earned_micro", "fee_micro", "nav_change_micro")),
                         (-512_520_000, 871_430_000, 57_776_016, 301_133_984))
        diff = report.differences(e, c)
        self.assertEqual((diff["after_cash_micro"]["date"], diff["after_cash_micro"]["absolute_micro"]),
                         ("2020-11-02", 84_522_829_554))
        self.assertEqual((diff["after_nav_micro"]["date"], diff["after_nav_micro"]["absolute_micro"]),
                         ("2020-12-15", 887_533_984))

    def test_changed_future_source_stops_before_rights_or_close(self):
        result = self.diagnostics["future_price"]
        self.assertEqual((result["status"], result["last_common"], result["unchanged_records"], result["last_callback"]),
                         ("STOP", "2020-06-05", 114, ["inputs", "2020-06-08"]))

    def test_changed_signal_mark_rejected_before_decision(self):
        result = self.diagnostics["changed_mark"]
        self.assertEqual((result["status"], result["issues"][0]["key"], result["last_callback"]),
                         ("STOP", "slices/2020-01-31/at_signal", ["at_signal", "2020-01-31"]))

    def test_missing_and_spurious_pairs_have_distinct_status(self):
        for name, status, last in (("missing_pair", "UNKNOWN", "2020-01-07"), ("extra_pair", "STOP", "2020-01-06")):
            result = self.diagnostics[name]
            self.assertEqual((result["status"], result["last_common"], result["last_callback"][0]), (status, last, "inputs"))
            self.assertEqual(result["dependencies"], [])
            self.assertTrue(result["issues"][0]["key"].endswith("/pair"))

    def test_missing_or_changed_confirmation_never_updates(self):
        for name, status in (("declined_price", "UNKNOWN"), ("changed_confirmation", "STOP")):
            result = self.diagnostics[name]
            self.assertEqual((result["status"], result["last_common"], result["last_callback"], result["dependencies"]),
                             (status, "2020-01-07", ["prepare_prices", "2020-01-08"], []))

    def test_two_matching_incomplete_copies_fail_independent_checks(self):
        for name, status in (("same_missing_joint", "UNKNOWN"), ("same_missing_session", "STOP"), ("hidden_refusal", "UNKNOWN")):
            result = self.diagnostics[name]
            self.assertEqual((result["status"], result["last_common"], result["common_records"]),
                             (status, "2020-01-07", 5))
            self.assertTrue(result["matching_resealed_tips"])
            self.assertFalse(any(value["complete"] for value in result["paths"].values()))

    def test_resealed_invalid_decisions_fail_on_initial_signal(self):
        baseline = self.current["E"].rows[0]["request"]["account"]
        for name, field, positive_targets in (
            ("relabeled_cash_as_e", "evidence/target_weight_from_nav", 0),
            ("same_missing_initial_orders", "orders/SYN.000", 16),
        ):
            with self.subTest(case=name):
                result = self.diagnostics[name]
                self.assertEqual((result["status"], result["common_records"], result["last_common"]),
                                 ("STOP", 0, "2019-12-31"))
                self.assertEqual(result["account"], baseline)
                self.assertEqual(result["issues"][0]["key"], f"journal/E/2019-12-31/{field}")
                self.assertEqual(result["paths"], dict.fromkeys(("nominal", "zero"),
                                                               {"status": "STOP", "accepted": 0, "complete": False}))
                self.assertTrue(result["matching_resealed_tips"])
                self.assertEqual((result["structural_records_per_copy"], result["initial_orders"],
                                  result["positive_initial_targets"]), (264, 0, positive_targets))

    def test_missing_zero_target_is_not_equivalent_to_zero(self):
        trial = self.current["C"]
        rows = deepcopy(trial.rows)
        row = rows[0]
        sid = min(row["packet"]["targets"])
        self.assertEqual(row["packet"]["targets"][sid]["shares"], 0)
        row["packet"] = deepcopy(row["packet"])
        for name in ("response", "packet"):
            del row[name]["targets"][sid]
        walker = adapter.bridge().walker()
        row["packet_sha256"] = walker.digest(row["packet"])
        rows, tip = experiment.reseal(rows)
        self.assertEqual(walker.verify_journal("C", trial.source.windows, rows, tip)["status"], "OK")
        proof = journal._verify_two_bound(trial.pins, "C", trial.source.windows, rows, tip, deepcopy(rows), tip)
        self.assertEqual((proof["status"], proof["common_records"], proof["issues"][0]["key"]),
                         ("UNKNOWN", 0, f"journal/C/2019-12-31/targets/{sid}"))

    def test_exit_flag_must_match_the_signed_universe(self):
        trial = self.current["E"]
        rows = deepcopy(trial.rows)
        index = next(i for i, row in enumerate(rows) if row["kind"] == "decision" and row["date"] == "2020-01-31")
        row = rows[index]
        sid = next(order["security_id"] for order in row["packet"]["orders"] if order["required_exit"])
        self.assertEqual(row["packet"]["targets"][sid]["shares"], 0)
        for name in ("response", "packet"):
            next(order for order in row[name]["orders"] if order["security_id"] == sid)["required_exit"] = False
        row["packet_sha256"] = adapter.bridge().walker().digest(row["packet"])
        rows, tip = experiment.reseal(rows)
        proof = journal._verify_two_bound(trial.pins, "E", trial.source.windows, rows, tip, deepcopy(rows), tip)
        self.assertEqual((proof["status"], proof["common_records"], proof["last_common"], proof["issues"][0]["key"]),
                         ("STOP", index, "2020-01-31", f"journal/E/2020-01-31/orders/{sid}"))
        self.assertEqual(proof["account"], row["request"]["account"])

    def test_continuing_after_refusal_is_detected(self):
        result = self.diagnostics["continued_after_refusal"]
        self.assertEqual((result["status"], result["last_common"]), ("STOP", "2020-01-07"))
        self.assertIn("после остановки", result["issues"][0]["reason"])

    def test_offline_cannot_hide_a_refused_side_inside_accepted_session(self):
        trial = self.current["E"]
        rows = deepcopy(trial.rows)
        response = experiment.session(rows, trial.first)["response"]
        response["joint"]["prices"] = adapter.bridge().refusal("UNKNOWN", "synthetic/close", "Нет цены")
        rows, tip = experiment.reseal(rows)
        proof = journal._verify_two_bound(trial.pins, "E", trial.source.windows, rows, tip, deepcopy(rows), tip)
        self.assertEqual((proof["status"], proof["last_common"], proof["issues"][0]["key"]),
                         ("STOP", "2020-01-07", "journal/E/2020-01-08/joint/prices"))

    def test_signed_inputs_detect_identical_missing_zero_rights(self):
        trial = self.current["C"]
        rows = deepcopy(trial.rows)
        answer = experiment.session(rows, "2020-12-30")["response"]
        self.assertEqual(answer["income"]["earned"][0]["amount_micro"], 0)
        answer["income"]["earned"].clear()
        answer["income"]["rights"].clear()
        answer["advance"]["account"]["rights"].clear()
        rows, tip = experiment.reseal(rows)
        structural = adapter.bridge().walker().verify_journal("C", trial.source.windows, rows, tip)
        self.assertEqual(structural["status"], "OK")
        proof = journal._verify_two_bound(trial.pins, "C", trial.source.windows, rows, tip, deepcopy(rows), tip)
        self.assertEqual((proof["status"], proof["last_common"], proof["issues"][0]["key"]),
                         ("STOP", "2020-12-29", "journal/C/2020-12-30/earned"))


if __name__ == "__main__":
    unittest.main()
