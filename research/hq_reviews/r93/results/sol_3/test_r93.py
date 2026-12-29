from copy import deepcopy
import csv
from dataclasses import replace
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

import analysis
from isolated import SID, pair_fixture, trace_first_right
from pairing import Book, PairError, UNKNOWN, reconcile
import run


class PairContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cases, cls.cal, cls.adapter = run.load_inputs(ROOT)
        cls.h, cls.m = (pair_fixture(cls.cases["2021"], cls.cal["2021"], cls.adapter, m)
                        for m in ("H", "M"))

    def test_summarize_preserves_r92_report(self):
        self.assertEqual(analysis.summarize(self.h), analysis.R92.summarize(self.h))
        self.assertEqual(analysis.summarize(self.h)["confirmed_days"], 4)

    def test_pair_contract_and_independent_common_and_exclusive_amounts(self):
        result = analysis.compare_pair(self.h, self.m)
        self.assertEqual((result["status"], result["year"], result["pair"], result["through"], result["transitions"]),
                         ("OK", "2021", "H-M", "2021-01-07", 4))
        sums = result["totals"]
        self.assertEqual((sums["common_earned_diff_micro"], sums["exclusive_earned_diff_micro"]),
                         (250000, 125000))
        self.assertEqual((sums["earned_diff_micro"], sums["paid_diff_micro"], sums["open_diff_micro"]),
                         (375000, 375000, 0))
        self.assertTrue(all(r["daily_residual_micro"] == r["cumulative_residual_micro"] == 0
                            for r in result["rows"]))

    def test_reversing_books_reverses_the_signed_amounts(self):
        direct = analysis.compare_pair(self.h, self.m)
        inverse = analysis.compare_pair(self.m, self.h)
        self.assertEqual(inverse["pair"], "M-H")
        for key in ("earned_diff_micro", "paid_diff_micro", "open_diff_micro", "common_earned_diff_micro",
                    "exclusive_earned_diff_micro", "available_rights_cash_diff_micro"):
            self.assertEqual(inverse["totals"][key], -direct["totals"][key])
        self.assertEqual(inverse["totals"]["right_only_earned_diff_micro"], -125000)

    def test_zero_claim_and_nonexistent_claim_are_distinct(self):
        result = analysis.compare_pair(self.h, self.m)
        r = next(r for r in result["claim_rows"] if r["group"] == "RIGHT_ONLY")
        self.assertEqual(r["right_opening_qty"], 1)
        self.assertIsNone(r["left_claim"])
        self.assertEqual(r["right_claim"]["amount_micro"], 0)
        self.assertEqual(r["right_claim"]["end_state"], "PAID")
        self.assertEqual(r["earned_diff_micro"], 0)

    def test_full_sale_preserves_claim_key_and_payment_after_holdings_drop(self):
        result = analysis.compare_pair(self.h, self.m)
        r = next(r for r in result["claim_rows"] if r["group"] == "COMMON")
        self.assertEqual((r["left_opening_qty"], r["left_closing_qty"]), (2, 0))
        self.assertEqual((r["left_claim"]["amount_micro"], r["right_claim"]["amount_micro"]), (500000, 250000))
        self.assertEqual(r["left_claim"]["pay_close"], "2021-01-05")
        self.assertEqual(r["left_claim"]["first_confirmed_available_open"], "2021-01-06")

    def test_payment_close_and_available_next_open_are_distinct(self):
        result = analysis.compare_pair(self.h, self.m)
        pay, opening, later = result["rows"][1:]
        self.assertEqual((pay["paid_diff_micro"], pay["available_rights_cash_diff_micro"]), (250000, 0))
        self.assertEqual((opening["earned_diff_micro"], opening["rights_available_today_diff_micro"]), (0, 250000))
        self.assertEqual(opening["cumulative_paid_diff_micro"], 375000)
        self.assertEqual(later["available_rights_cash_diff_micro"], 375000)

    def test_common_prefix_does_not_depend_on_absent_future_days(self):
        paths = (run._prefix(self.h, 2), run._prefix(self.m, 2))
        result = analysis.compare_pair(*paths)
        self.assertEqual((result["status"], result["through"], result["transitions"]), ("OK", "2021-01-05", 2))
        self.assertEqual(result["totals"]["open_diff_micro"], 125000)
        self.assertEqual(result["totals"]["available_rights_cash_diff_micro"], 0)
        r = next(r for r in result["claim_rows"] if r["group"] == "COMMON")
        self.assertEqual(r["left_claim"]["pay_close"], "2021-01-05")
        self.assertEqual(r["left_claim"]["available_open"], "2021-01-06")
        self.assertEqual(r["left_claim"]["first_confirmed_available_open"], UNKNOWN)
        held = next(r for r in result["claim_rows"] if r["group"] == "LEFT_ONLY")
        self.assertEqual(held["left_claim"]["end_state"], "OPEN")
        self.assertEqual(held["left_claim"]["planned_pay_close"], "2021-01-06")

    def test_mismatched_confirmed_boundaries_are_rejected(self):
        r = analysis.compare_pair(self.h, run._prefix(self.m, 3))
        self.assertEqual((r["status"], r["issues"][0]["reason"]), ("STOP", "DIFFERENT_COMPARISON_BOUNDARIES"))
        self.assertEqual(r["rows"], [])

    def test_future_rows_on_short_declared_path_are_not_audited(self):
        left = run._prefix(self.h, 2)
        left["days"].append(object())
        with patch.object(analysis, "summarize", side_effect=AssertionError):
            result = analysis.compare_pair(left, run._prefix(self.m, 2))
        self.assertEqual((result["status"], result["issues"][0]["reason"]),
                         ("STOP", "DAYS_DO_NOT_MATCH_DECLARED_BOUNDARY"))

    def test_no_confirmed_transition_is_unknown(self):
        r = analysis.compare_pair(run._prefix(self.h, 0), run._prefix(self.m, 0))
        self.assertEqual((r["status"], r["transitions"], r["through"]), (UNKNOWN, 0, "2020-12-31"))
        self.assertEqual(r["issues"][0]["reason"], "NO_COMMON_TRANSITION")

    def test_cross_year_paths_fail_without_loading_states(self):
        old = pair_fixture(self.cases["2019"], self.cal["2019"], self.adapter, "M")
        with patch.object(analysis, "summarize", side_effect=AssertionError):
            r = analysis.compare_pair(self.h, old)
        self.assertEqual((r["status"], r["issues"][0]["reason"]), ("STOP", "CROSS_YEAR_PAIR"))

    def test_partial_price_gap_does_not_produce_money_values(self):
        changed = deepcopy(self.m)
        del changed["days"][1]["observation"]["prices_cents"]["CUSIP.ZZ0000001"]
        r = analysis.compare_pair(self.h, changed)
        self.assertEqual((r["status"], r["transitions"], r["through"]), (UNKNOWN, 1, "2021-01-04"))
        self.assertEqual(r["issues"][0]["reason"], "REQUIRED_CLOSE_MISSING")
        self.assertEqual(r["totals"], {})

    def test_pair_audit_reads_no_files_and_mutates_no_inputs(self):
        before = deepcopy((self.h, self.m))
        with patch("pathlib.Path.read_bytes", side_effect=AssertionError), patch("builtins.open", side_effect=AssertionError):
            first = analysis.compare_pair(self.h, self.m)
            second = analysis.compare_pair(self.h, self.m)
        self.assertEqual(first, second)
        self.assertEqual((self.h, self.m), before)


class RightsIdentityTests(unittest.TestCase):
    def setUp(self):
        self.d0, self.d1, self.d2 = "2018-12-31", "2019-01-02", "2019-01-03"
        self.claim = {
            "security_id": SID, "origin": self.d0, "source": "INITIAL",
            "amount_micro": 250000, "end_state": "PAID", "pay_close": self.d1,
            "first_confirmed_available_open": self.d2,
        }

    def book(self, model, opening):
        days = tuple({
            "date": day, "signal": self.d0, "earned_micro": 0, "paid_micro": opening if i == 0 else 0,
            "open_claims_micro": 0, "closing_cash_micro": 1000000000 + opening,
            "closing_unsettled_micro": 0, "closing_nav_micro": 1000000000 + opening,
            "decision_cash_micro": 1000000000 if i == 0 else "OUTSIDE",
        } for i, day in enumerate((self.d1, self.d2)))
        return Book("2019", model, self.d0, (self.d0, self.d1), days, (),
                    (self.claim,) if opening else (), opening)

    def test_initial_right_at_signal_appears_in_decision_as_claim(self):
        r = reconcile(self.book("H", 250000), self.book("M", 0))
        self.assertEqual((r["totals"]["initial_open_diff_micro"], r["totals"]["earned_diff_micro"],
                          r["totals"]["paid_diff_micro"]), (250000, 0, 250000))
        self.assertEqual(r["claim_rows"][0]["group"], "INITIAL")
        signal = r["decisions"][0]
        self.assertEqual((signal["open_diff_micro"], signal["decision_rights_diff_micro"]), (0, 250000))
        self.assertEqual((signal["decision_cash_diff_micro"], signal["available_rights_cash_diff_micro"]), (0, 0))
        self.assertEqual(r["rows"][1]["available_rights_cash_diff_micro"], 250000)

    def test_equal_aggregate_with_wrong_right_opening_date_is_rejected(self):
        book = self.book("H", 250000)
        changed = replace(book, claims=({**self.claim, "first_confirmed_available_open": self.d1},))
        with self.assertRaisesRegex(PairError, "AVAILABILITY_NOT_NEXT_CONFIRMED_OPEN"):
            reconcile(changed, self.book("M", 0))

    def test_nonzero_unreconciled_open_rights_are_rejected(self):
        original = self.book("H", 250000)
        broken = replace(original, days=({**original.days[0], "open_claims_micro": 250000}, original.days[1]))
        with self.assertRaisesRegex(PairError, "DAILY_RIGHTS_DO_NOT_RECONCILE"):
            reconcile(broken, self.book("M", 0))


class ArchiveAndTraceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cases, cls.cal, cls.adapter = run.load_inputs(ROOT)
        cls.r = run.archive_pairs(ROOT, cls.cases, cls.cal, cls.adapter)
        cls.trace = [r for y in run.YEARS for r in trace_first_right(cls.cases[y], cls.cal[y], cls.adapter)]

    def test_manifests_and_all_archived_confirmed_dates(self):
        self.assertEqual(len(run.input_versions(ROOT)["sha256"]), 34)
        self.assertEqual([(r["year"], r["pair"]) for r in self.r],
                         [(y, p) for y in run.YEARS for p in ("H-M", "H-B", "B-M")])
        self.assertTrue(all(r["transitions"] == 252 and r["through"] == r["year"] + "-12-31" for r in self.r))
        self.assertTrue(all(r["totals"]["common_earned_diff_micro"] == 0 for r in self.r))

    def test_old_cash_gap_after_equal_earnings_and_decision_claims(self):
        affected = {("2019", "H-B"): (4525375000, 4273125000, 252250000, 209),
                    ("2021", "H-B"): (4526250000, 4274250000, 252000000, 211)}
        for w in self.r:
            t = w["totals"]
            values = tuple(t[k] for k in ("earned_diff_micro", "paid_diff_micro", "open_diff_micro"))
            n = t["equal_earned_available_rights_cash_gap_days"]
            if w["pair"] == "H-M":
                self.assertEqual((*values, n, t["decision_rights_gap_days"]), (0, 0, 0, 0, 0))
                continue
            e, p, o, count = affected[w["year"], "H-B"]
            sign = 1 if w["pair"] == "H-B" else -1
            self.assertEqual(values, (e * sign, p * sign, o * sign))
            self.assertEqual((n, t["equal_daily_earned_days"], t["decision_rights_gap_days"]), (count, 229, 11))
            self.assertEqual(t["common_earned_diff_micro"], 0)

    def test_r92_zero_and_end_of_year_open_rights_are_preserved(self):
        result = next(r for r in self.r if r["year"] == "2019" and r["pair"] == "H-B")
        open_right = next(r["left_claim"] for r in result["claim_rows"]
                          if r["left_claim"] and r["left_claim"]["end_state"] == "OPEN")
        self.assertEqual((open_right["origin"], open_right["amount_micro"], open_right["available_open"]),
                         ("2019-12-31", 252250000, "OUTSIDE"))
        zeros = [r["left_claim"] for r in result["claim_rows"] if r["left_claim"] is not None
                 and not r["left_claim"]["amount_micro"]]
        self.assertEqual(len(zeros), 11)

    def test_first_sid16_right_same_amount_before_and_after_sale(self):
        expected = {"2019": ("2019-01-31", "2019-02-01", "2019-02-04", "2019-02-28"),
                    "2021": ("2021-01-29", "2021-02-01", "2021-02-02", "2021-02-26")}
        for year in run.YEARS:
            years = [r for r in self.trace if r["year"] == year]
            sold = [r for r in years if r["scenario"] == "SELL_ONE_AFTER_RIGHT"]
            held = [r for r in years if r["scenario"] == "HOLD_ONE"]
            self.assertEqual([r["nav_contribution_micro"] for r in sold], [250000] * 5)
            self.assertEqual([r["nav_contribution_micro"] for r in sold], [r["nav_contribution_micro"] for r in held])
            self.assertEqual({r["quantity_after_origin_close"] for r in sold}, {0})
            self.assertEqual(tuple(sold[0][f] for f in ("origin", "model_pay_close", "model_available_open",
                                                         "first_eligible_signal")), expected[year])
            self.assertEqual((sold[2]["nav_change_from_right_micro"], sold[2]["cash_change_from_right_micro"],
                              sold[2]["available_cash_from_right_micro"]), (0, 250000, 0))

    def test_old_first_signal_distinguishes_cash_from_receivable(self):
        first = next(r for r in self.r if r["year"] == "2019" and r["pair"] == "H-B")["decisions"][0]
        self.assertEqual((first["date"], first["decision_rights_diff_micro"], first["decision_cash_diff_micro"]),
                         ("2019-01-31", 230500000, -30239069))
        self.assertEqual(first["available_rights_cash_diff_micro"], 0)


class ProgramTests(unittest.TestCase):
    def test_expected_artifacts_are_written_in_a_new_directory(self):
        with tempfile.TemporaryDirectory() as work:
            target = Path(work) / "output"
            run.run(ROOT, target)
            self.assertEqual(len(list(target.iterdir())), 9)
            checked = {"archive_pair_days.csv": 1512, "archive_claim_pairs.csv": 210, "archive_signals.csv": 66,
                       "sid16_trace.csv": 20}
            for name, n in checked.items():
                with (target / name).open(newline="", encoding="utf-8") as file:
                    self.assertEqual(len(list(csv.DictReader(file))), n)
            report = json.loads((target / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual({r["status"] for r in report["pair_probe_outcomes"]}, {"OK", "STOP", UNKNOWN})
            self.assertEqual(report["r93_joint_paths"], UNKNOWN)
            self.assertIn("211/229", (target / "section.md").read_text(encoding="utf-8"))

    def test_cli_writes_stop_on_mismatched_hash(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            p = root / run.R93
            p.mkdir(parents=True)
            relative = run.R93 / "wrong.csv"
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
