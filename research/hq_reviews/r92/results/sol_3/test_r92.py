from copy import deepcopy
import csv
from fractions import Fraction
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


ROLE = Path(__file__).resolve().parent
ROOT = ROLE.parents[4]
sys.path.insert(0, str(ROLE))

from analysis import Calendar, MICRO, OUTSIDE, UNKNOWN, summarize
from fixture import SID, example
from isolated import event_examples, rank_events, rights_request
import run


class PinnedEventTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cases, cls.cal, cls.adapter = run.load_inputs(ROOT)
        cls.events, cls.variants, cls.refusals = [], [], []
        for y in run.YEARS:
            out = event_examples(cls.cases[y], cls.cal[y], cls.adapter)
            for total, new in zip((cls.events, cls.variants, cls.refusals), out, strict=True):
                total.extend(new)
        cls.ranks = rank_events(cls.events)

    def test_manifest_and_distinct_year_event_coverage(self):
        self.assertEqual(len(run.input_versions(ROOT)["sha256"]), 25)
        self.assertEqual((len(self.events), len(self.variants)), (70, 140))
        for y in run.YEARS:
            rows = [r for r in self.events if r["year"] == y]
            self.assertEqual(len(rows), 35)
            self.assertEqual(len({r["date"] for r in rows}), 24)
            self.assertEqual(len({r["date"] for r in rows if r["date_events"] == 2}), 11)
            self.assertEqual(sum(r["right_100_micro"] == 0 for r in rows), 12)
            self.assertTrue(all(r["coverage_codes"] in (16, 17) for r in rows))

    def test_100_incoming_on_first_date_is_refused_and_zero_is_only_arithmetic(self):
        self.assertEqual([(r["date"], r["response"]["issues"][0]["reason"]) for r in self.refusals],
                         [("2019-01-02", "INVALID_START_STATE"), ("2021-01-04", "INVALID_START_STATE")])
        failed = [r for r in self.variants if r["adapter_status"] == "STOP"]
        self.assertEqual(len(failed), 2)
        for row in failed:
            self.assertEqual(row["scenario"], "SELL_ALL_100")
            self.assertEqual(row["earned_micro"], 0)
            self.assertEqual(row["evidence"], "ISOLATED_ARITHMETIC_ONLY")
            self.assertIsNone(row["r83_right_key_observed"])

    def test_sale_retains_right_buy_cannot_create_retroactive_right(self):
        events = {(r["year"], r["date"], r["security_id"]): r for r in self.events}
        for row in self.variants:
            event = events[row["year"], row["date"], row["security_id"]]
            amount = event["right_100_micro"]
            if row["scenario"] == "SELL_ALL_100":
                self.assertEqual((row["earned_micro"], row["post_basis_earned_micro"]), (amount, 0))
                self.assertEqual(row["post_basis_minus_base_bp_of_100"], -event["right_100_bp"])
            else:
                self.assertEqual((row["earned_micro"], row["post_basis_earned_micro"]), (0, amount))
                self.assertEqual(row["post_basis_minus_base_bp_of_100"], event["right_100_bp"])
                self.assertEqual(row["adapter_status"], "OK")
                self.assertFalse(row["r83_right_key_observed"])

    def test_a_zero_rate_for_a_held_security_keeps_its_identity(self):
        zeros = [r for r in self.variants if r["earned_micro"] == 0 and r["scenario"] == "SELL_ALL_100"
                 and r["adapter_status"] == "OK"]
        self.assertEqual(len(zeros), 22)
        self.assertTrue(all(r["r83_right_key_observed"] is True for r in zeros))

    def test_dollars_and_bp_rank_groups_no_strict_reversals(self):
        for result, ties in zip(self.ranks, (120, 121), strict=True):
            self.assertEqual((result["pairs"], result["strict_reversals"], result["dollar_ties_split_by_bp"]),
                             (595, 0, ties))
            lo, mid, hi = result["amount_groups"]
            self.assertLess(lo["max_bp"], mid["min_bp"])
            self.assertLess(mid["max_bp"], hi["min_bp"])
            self.assertEqual(hi["max_bp"], Fraction(250000, 923))
        a, b = self.ranks[0]["first_dollar_tie_split"]
        self.assertEqual((a["date"], b["date"]), ("2019-01-31", "2019-02-28"))
        self.assertEqual((a["close_cents"], b["close_cents"]), (1089, 1093))
        self.assertEqual((a["right_100_bp"], b["right_100_bp"]), (Fraction(250000, 1089), Fraction(250000, 1093)))

    def test_timing_uses_first_later_session_and_right_censoring(self):
        for year in run.YEARS:
            events = [r for r in self.events if r["year"] == year]
            inside = [r for r in events if r["model_available_open"] != OUTSIDE]
            outside = [r for r in events if r["model_available_open"] == OUTSIDE]
            self.assertEqual((len(inside), len(outside)), (34, 1))
            self.assertEqual(outside[0]["date"], f"{year}-12-31")
            self.assertEqual(outside[0]["observation_end"], f"{year}-12-31")
            self.assertIsNone(outside[0]["origin_to_pay_sessions"])
            self.assertEqual(max(r["origin_to_pay_calendar_days"] for r in inside), 7)
            self.assertEqual(max(r["origin_to_available_calendar_days"] for r in inside), 8)
            self.assertEqual({r["pay_to_available_sessions"] for r in inside}, {1})
        r = next(r for r in self.events if r["year"] == "2021" and r["pay_to_available_calendar_days"] == 4)
        self.assertLess(r["model_pay_close"], r["model_available_open"])

    def test_simultaneous_events_coverage_detects_missing_record(self):
        case = self.cases["2021"]
        day = next(d for d, ob in sorted(case["sessions"].items()) if len(ob["events"]) == 2)
        start = min(case["signals"])
        # Запрос чужой даты не переносит запись, а удаление при прежнем покрытии дает отказ
        sample = example(case, self.cal["2021"], self.adapter)["initial"]
        self.assertEqual(sample["date"], start)
        cal = Calendar("2021", self.cal["2021"])
        prior = cal.sessions[cal.sessions.index(day) - 1]
        request = rights_request("2021", day, case["sessions"][day], self.cal["2021"], {**sample, "date": prior})
        self.assertEqual(self.adapter.process(request)["status"], "OK")
        request["events"] = request["events"][:1]
        refused = self.adapter.process(request)
        self.assertEqual((refused["status"], refused["issues"][0]["reason"]), ("STOP", "COVERAGE_EVENT_MISMATCH"))


class PathAuditTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cases, cls.cal, cls.adapter = run.load_inputs(ROOT)
        cls.source = example(cls.cases["2021"], cls.cal["2021"], cls.adapter)

    def test_audit_is_pure_and_preserves_input(self):
        original = deepcopy(self.source)
        with patch("pathlib.Path.read_bytes", side_effect=AssertionError), patch("builtins.open", side_effect=AssertionError):
            a = summarize(self.source)
            b = summarize(self.source)
        self.assertEqual(a, b)
        self.assertEqual(self.source, original)
        self.assertEqual((a["status"], a["confirmed_days"], a["completed_year"]), ("OK", 5, False))
        self.assertEqual(a["last_confirmed_date"], "2021-01-08")
        self.assertEqual(a["account_at_boundary"], self.source["days"][-1]["day"]["account"])

    def test_incoming_mark_moves_even_when_fully_sold(self):
        report = summarize(self.source)
        d1, d2 = report["days"][:2]
        self.assertEqual((d1["price_change_micro"], d1["earned_micro"], d1["nav_change_micro"]),
                         (0, 0, -275700))
        self.assertEqual((d2["price_change_micro"], d2["earned_micro"], d2["fees_micro"], d2["nav_change_micro"]),
                         (MICRO, 25 * MICRO, 276000, 25724000))
        marks = report["valuation"][1]
        self.assertEqual((marks["quantity_before"], marks["quantity_after"], marks["close_cents"]), (100, 0, 920))
        self.assertTrue(all(r["nav_identity_residual_micro"] == 0 for r in report["days"]))

    def test_no_trade_payment_and_next_open_error_not_income(self):
        report = summarize(self.source)
        pay, following, release = report["days"][2:]
        self.assertEqual((pay["filled_orders"], pay["paid_micro"], pay["nav_change_micro"]), (0, 25 * MICRO, 0))
        self.assertEqual(pay["closing_cash_micro"] - pay["cash_before_payment_micro"], 25 * MICRO)
        self.assertEqual(pay["double_income_nav_error_micro"], 25 * MICRO)
        self.assertEqual(pay["premature_cash_error_micro"], 25 * MICRO)
        self.assertEqual(pay["premature_cash_nav_error_micro"], 0)
        self.assertEqual(following["premature_cash_error_micro"], 0)
        self.assertEqual((release["released_sales_micro"], release["nav_change_micro"]), (919724000, 0))
        self.assertEqual(report["claims"][0]["first_confirmed_available_open"], "2021-01-07")

    def test_pending_claim_stays_open_if_path_stops_before_due_close(self):
        trial = deepcopy(self.source)
        trial["days"] = trial["days"][:2]
        trial.update(status=UNKNOWN, issues=[{"key": "2021-01-06/price", "reason": "MISSING_PRICE"}],
                     stop_date="2021-01-06", stop_op="close")
        got = summarize(trial)
        self.assertEqual((got["status"], got["confirmed_days"], got["paid_micro"], got["open_micro_at_boundary"]),
                         (UNKNOWN, 2, 0, 25 * MICRO))
        self.assertEqual((got["stop_op"], got["claims"][0]["end_state"], got["claims"][0]["pay_close"]),
                         ("close", "OPEN", UNKNOWN))
        self.assertEqual(got["claims"][0]["planned_pay_close"], "2021-01-06")

    def test_confirmed_payment_and_unconfirmed_next_open_are_distinct(self):
        trial = deepcopy(self.source)
        trial["days"] = trial["days"][:3]
        got = summarize(trial)
        self.assertEqual(got["claims"][0]["pay_close"], "2021-01-06")
        self.assertEqual(got["claims"][0]["available_open"], "2021-01-07")
        self.assertEqual(got["claims"][0]["first_confirmed_available_open"], UNKNOWN)

    def test_zero_rate_and_outside_payment_remain_separate_claim_states(self):
        zero = summarize(example(self.cases["2021"], self.cal["2021"], self.adapter, rate="0"))
        self.assertEqual((zero["earned_count"], zero["zero_earned_count"], zero["zero_paid_count"]), (1, 1, 1))
        self.assertEqual(zero["claims"][0]["end_state"], "PAID")
        outside = summarize(example(self.cases["2021"], self.cal["2021"], self.adapter, pay_outside=True))
        self.assertEqual((outside["open_count_at_boundary"], outside["open_micro_at_boundary"]), (1, 25000000))
        self.assertEqual((outside["claims"][0]["pay_close"], outside["claims"][0]["available_open"]),
                         (OUTSIDE, OUTSIDE))

    def test_unfilled_required_exit_preserves_held_position_and_right(self):
        p = example(self.cases["2021"], self.cal["2021"], self.adapter, unfilled=True)
        got = summarize(p)
        d = got["days"][1]
        self.assertEqual((d["filled_orders"], d["new_net_sale_receivable_micro"], d["fees_micro"]), (0, 0, 0))
        self.assertEqual(d["earned_micro"], 25 * MICRO)
        self.assertEqual(got["account_at_boundary"]["stock"], {SID: 100})
        self.assertEqual(p["days"][1]["day"]["failed_exits"], [SID])

    def test_current_marks_mismatch_is_stop_and_future_is_discarded(self):
        p = deepcopy(self.source)
        p["days"][1]["close"]["prices_cents"][SID] += 1
        p["days"][2] = {}
        got = summarize(p)
        self.assertEqual((got["status"], got["stop_date"], got["confirmed_days"]), ("STOP", "2021-01-05", 1))
        self.assertEqual(got["issues"][0]["reason"], "CLOSE_DIFFERS_FROM_OBSERVATION")
        self.assertEqual(got["account_at_boundary"], p["days"][0]["day"]["account"])

    def test_missing_current_mark_is_unknown_and_never_zero(self):
        p = deepcopy(self.source)
        del p["days"][1]["observation"]["prices_cents"][SID]
        got = summarize(p)
        self.assertEqual((got["status"], got["issues"][0]["reason"], got["confirmed_days"]),
                         (UNKNOWN, "REQUIRED_CLOSE_MISSING", 1))

    def test_unsettled_release_checked_per_sale_not_just_by_total(self):
        p = deepcopy(self.source)
        p["days"][1]["day"]["account"]["unsettled"][0]["release"] = "2021-01-07"
        got = summarize(p)
        self.assertEqual((got["status"], got["confirmed_days"], got["issues"][0]["reason"]),
                         ("STOP", 1, "INVALID_SALE_RELEASE"))

    def test_bookkeeping_with_double_payment_even_if_nav_adds_up_is_stopped(self):
        p = deepcopy(self.source)
        dest = p["days"][2]["day"]["account"]
        for name in ("cash_micro", "nav_micro"):
            dest[name] += 25 * MICRO
        got = summarize(p)
        self.assertEqual((got["status"], got["confirmed_days"], got["issues"][0]["reason"]),
                         ("STOP", 2, "CASH_PAYMENT_MISMATCH"))

    def test_buy_funding_does_not_use_later_payments(self):
        p = deepcopy(self.source)
        p["days"][0]["reserve_micro"] -= 1
        got = summarize(p)
        self.assertEqual((got["status"], got["confirmed_days"], got["issues"][0]["reason"]),
                         ("STOP", 0, "BUY_RESERVE_EXCEEDS_OPENING_CASH"))

    def test_calendar_holiday_and_weekend_in_sale_t_plus_two(self):
        cal_19, cal_21 = (Calendar(y, self.cal[y]) for y in run.YEARS)
        self.assertEqual(cal_19.sales_open("2019-01-03"), "2019-01-08")
        self.assertEqual(cal_21.sales_open("2021-01-05"), "2021-01-08")
        self.assertEqual(cal_21.sales_open("2021-12-30"), OUTSIDE)

    def test_unannounced_short_prefix_is_unknown(self):
        path = deepcopy(self.source)
        del path["prefix"]
        result = summarize(path)
        self.assertEqual((result["status"], result["confirmed_days"], result["issues"][0]["reason"]),
                         (UNKNOWN, 5, "INCOMPLETE_UNDECLARED_PREFIX"))


class ProgramTests(unittest.TestCase):
    def test_output_is_complete_and_preserves_unknown_and_stop(self):
        with tempfile.TemporaryDirectory() as work:
            target = Path(work) / "output"
            run.run(ROOT, target)
            self.assertEqual(len(list(target.iterdir())), 10)
            report = json.loads((target / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual((report["event_examples"], report["post_basis_variants"]), (70, 140))
            self.assertEqual({r["status"] for r in report["practice_statuses"]}, {"OK", "STOP", UNKNOWN})
            self.assertEqual(report["actual_spendability"], UNKNOWN)
            with (target / "post_basis.csv").open(newline="", encoding="utf-8") as file:
                rows = list(csv.DictReader(file))
            self.assertEqual(len(rows), 140)
            self.assertTrue(any(r["post_basis_minus_base_bp_of_100_exact"] == "250000/923" for r in rows))
            text = (target / "section.md").read_text(encoding="utf-8")
            self.assertIn("270,855905", text)
            self.assertIn("919,724", text)

    def test_cli_writes_stop_on_mismatched_hash(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            p = root / run.R92
            p.mkdir(parents=True)
            relative = run.R92 / "wrong.csv"
            (root / relative).write_text("wrong\n", encoding="utf-8")
            (p / "sol_3.sha256").write_text(f"{'0' * 64}  {relative}\n", encoding="utf-8")
            target = root / "output"
            proc = subprocess.run([sys.executable, "-I", "-B", str(ROLE / "run.py"), str(root), str(target)],
                                  capture_output=True, text=True, check=False)
            self.assertEqual(proc.returncode, 1)
            report = json.loads((target / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(report["status"], "STOP")
            self.assertEqual(report["issues"], [{"key": relative.as_posix(), "reason": "INPUT_HASH_MISMATCH"}])


if __name__ == "__main__":
    unittest.main()
