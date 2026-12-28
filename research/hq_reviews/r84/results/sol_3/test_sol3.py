import copy
import importlib.util
import json
from pathlib import Path
import sys
import unittest


ROLE = Path(__file__).resolve().parent
ROOT = ROLE.parents[4]
sys.path.insert(0, str(ROLE))

from analysis import UNKNOWN, summarize
from run import BASE, START_NAV, code, input_versions, load_inputs, make_path, witness


class RightsAnalysisTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cases, cls.calendars, rights = load_inputs(ROOT)
        cls.rights = staticmethod(rights)
        cls.paths = {year: make_path(cls.cases[year], cls.calendars[year], cls.rights)
                     for year in cls.cases}
        cls.reports = {year: summarize(path) for year, path in cls.paths.items()}

    def february(self, year):
        signal = sorted(self.cases[year]["signals"])[1]
        return self.cases[year]["signals"][signal]["next_session"]

    def variant(self, year, day, sid, terms, **kwargs):
        return make_path(self.cases[year], self.calendars[year], self.rights,
                         variation=(day, sid, terms), **kwargs)

    def test_pinned_inputs(self):
        record = input_versions(ROOT)
        self.assertEqual(record["base_commit"], BASE)
        self.assertEqual(len(record["sha256"]), 16)

    def test_entry_point_imports_without_fixture_or_runner(self):
        spec = importlib.util.spec_from_file_location("r84_hq_sol3", ROLE / "analysis.py")
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        spec.loader.exec_module(module)
        self.assertEqual(module.summarize(self.paths["2019"]), self.reports["2019"])

    def test_full_roll_forward_on_both_calendars(self):
        for year, report in self.reports.items():
            with self.subTest(year=year):
                self.assertEqual((report["status"], report["completed_year"], report["confirmed_days"]),
                                 ("OK", True, 252))
                self.assertEqual((report["initial_nav_micro"], report["initial_open_count"]), (START_NAV, 0))
                self.assertEqual((report["earned_count"], report["paid_count"],
                                  report["open_count_at_boundary"]), (9, 8, 1))
                self.assertEqual((report["earned_micro"], report["paid_micro"], report["year_end_open_micro"]),
                                 (20_750_000, 16_750_000, 4_000_000))
                self.assertEqual(len(report["events"]), 35)
                self.assertEqual(report["days"][-1]["closing_nav_micro"], 100_020_186_000)
                prior = 0
                for row in report["days"]:
                    self.assertEqual(row["opening_claims_micro"], prior)
                    self.assertEqual(row["open_claims_micro"],
                                     prior + row["earned_micro"] - row["paid_micro"])
                    self.assertEqual(row["closing_cash_micro"] - row["cash_before_payment_micro"],
                                     row["paid_micro"])
                    prior = row["open_claims_micro"]

    def test_sales_pay_at_different_closes(self):
        expected = {"2019": ("2019-02-06", "2019-02-07", "2019-02-28"),
                    "2021": ("2021-02-08", "2021-02-09", "2021-02-26")}
        for year, report in self.reports.items():
            sale_day = self.february(year)
            claim = next(row for row in report["claims"] if row["security_id"] == code(1))
            accrual = next(row for row in report["events"] if row["date"] == sale_day
                           and row["security_id"] == code(1))
            self.assertEqual((accrual["quantity_before"], accrual["quantity_after"]), (32, 0))
            self.assertEqual(claim["origin"], sale_day)
            self.assertEqual(claim["amount_micro"], 4_000_000)
            self.assertEqual(claim["planned"], year + "-02-06")
            self.assertEqual((claim["pay_close"], claim["available_open"], claim["first_decision_cash_date"]),
                             expected[year])
            self.assertIs(claim["eligible_decision_logged"], True)
            self.assertEqual(report["actual_spendability"], UNKNOWN)

    def test_outside_and_paid_at_last_close(self):
        for year, base in self.reports.items():
            end = year + "-12-31"
            out = next(row for row in base["claims"] if row["planned"] == "OUTSIDE")
            self.assertEqual((out["end_state"], out["amount_micro"], out["pay_close"],
                              out["first_decision_cash_date"]), ("OPEN", 4_000_000, "OUTSIDE", "OUTSIDE"))
            inside = summarize(self.variant(year, end, code(10), {"scheduled": end}))
            self.assertEqual(inside["status"], "OK")
            row = next(row for row in inside["claims"] if row["origin"] == end)
            self.assertEqual((inside["year_end_open_micro"], row["pay_close"], row["available_open"],
                              row["first_decision_cash_date"]), (0, end, "OUTSIDE", "OUTSIDE"))

    def test_zero_rate_and_no_position_are_distinct(self):
        report = self.reports["2021"]
        april = next(row for row in report["events"] if row["date"] == "2021-04-01"
                     and row["security_id"] == code(5))
        jan = report["events"][0]
        self.assertEqual((april["rate_micro_per_share"], april["incoming_position"]), (0, "HELD"))
        self.assertEqual((jan["rate_micro_per_share"], jan["incoming_position"]), (0, "NO_POSITION"))
        zeros = [row for row in report["claims"] if row["amount_micro"] == 0]
        self.assertEqual([(row["security_id"], row["pay_close"]) for row in zeros],
                         [(code(5), "2021-04-01")])

    def test_basis_and_double_income_separate(self):
        for report in self.reports.values():
            basis = report["basis_error"]
            self.assertEqual((basis["lost_right_keys"], basis["added_right_keys"], basis["lost_value_micro"],
                              basis["added_value_micro"], basis["net_nav_error_micro"],
                              basis["closing_cash_error_micro"], basis["net_nav_error_bp"]),
                             (5, 3, 8_750_000, 0, -8_750_000, -8_750_000, "-7/8"))
            self.assertEqual(report["double_income_error"],
                             {"nav_micro": 16_750_000, "cash_micro": 0, "nav_bp": "67/40", "cash_bp": "0"})
            self.assertEqual(sum(r["post_basis_nav_error_micro"] for r in report["days"]), -8_750_000)

    def test_positive_wrong_addition_preserves_baseline(self):
        for year, baseline in self.reports.items():
            report = summarize(self.variant(year, self.february(year), code(3), {"cash_usd": "0.375"}))
            self.assertEqual(report["claims"], baseline["claims"])
            self.assertEqual(report["paid_micro"], 16_750_000)
            basis = report["basis_error"]
            self.assertEqual((basis["added_value_micro"], basis["net_nav_error_micro"],
                              basis["closing_cash_error_micro"]), (3_000_000, -5_750_000, -5_750_000))

    def test_unknown_rate_is_conditional_on_incoming_quantity(self):
        year, day = "2021", self.february("2021")
        no_position = summarize(self.variant(year, day, code(3), {"cash_usd": ""}))
        row = next(row for row in no_position["events"] if (row["date"], row["security_id"]) == (day, code(3)))
        self.assertEqual((no_position["status"], row["terms"], row["earned_micro"]), ("OK", "UNKNOWN_RATE", 0))
        self.assertEqual(row["post_basis_earned_micro"], UNKNOWN)
        self.assertEqual(no_position["basis_error"]["net_nav_error_micro"], UNKNOWN)
        held = summarize(self.variant(year, day, code(1), {"cash_usd": ""}))
        self.assertEqual((held["status"], held["stop_op"], held["stop_date"],
                          held["last_confirmed_date"], held["year_end_open_micro"]),
                         ("STOP", "rights", day, "2021-01-29", UNKNOWN))
        self.assertEqual(held["open_micro_at_boundary"], 5_000_000)

    def test_missing_event_field_stops_validation_with_unknown(self):
        possible = copy.deepcopy(self.paths["2019"])
        day = self.february("2019")
        entry = next(row for row in possible["days"] if row["date"] == day)
        del entry["observation"]["events"][0]["cash_usd"]
        report = summarize(possible)
        self.assertEqual((report["status"], report["stop_date"], report["confirmed_days"]), (UNKNOWN, day, 21))
        self.assertIn("/cash_usd", report["issues"][0]["key"])

    def test_unknown_amount_due_after_prefix_keeps_known_cash_effect(self):
        year, day = "2021", self.february("2021")
        path = self.variant(year, day, code(3), {"cash_usd": "", "scheduled": "2021-02-08"}, until=day)
        report = summarize(path)
        self.assertEqual(report["status"], "OK")
        self.assertEqual(report["basis_error"]["net_nav_error_micro"], UNKNOWN)
        self.assertEqual(report["basis_error"]["closing_cash_error_micro"], 0)

    def test_premature_reserve_has_only_cash_effect(self):
        for year, report in self.reports.items():
            row = witness(year, report, self.cases[year])
            self.assertLess(row["decision_cash_micro"], row["test_reserve_micro"])
            self.assertGreaterEqual(row["premature_cash_micro"], row["test_reserve_micro"])
            self.assertEqual((row["premature_cash_error_micro"], row["premature_nav_error_micro"]),
                             (5_000_000, 0))

    def test_same_close_cash_rejected_on_signal(self):
        for year in self.cases:
            close = sorted(self.cases[year]["signals"])[1]
            path = self.variant(year, close, code(16), {"scheduled": close})
            report = summarize(path)
            claim = next(row for row in report["claims"] if row["origin"] == close)
            next_signal = sorted(self.cases[year]["signals"])[2]
            self.assertEqual((claim["pay_close"], claim["first_decision_cash_date"]), (close, next_signal))
            entry = next(row for row in path["days"] if row["date"] == close)
            entry["day"]["decision_account"]["cash_micro"] += 5_000_000
            error = summarize(path)
            self.assertEqual(error["status"], "STOP")
            self.assertEqual(error["issues"][0]["reason"], "DECISION_CASH_OR_NAV_MISMATCH")

    def test_missing_future_events_physical_prefix(self):
        year, until = "2021", self.february("2021")
        base = self.reports[year]
        path = make_path(self.cases[year], self.calendars[year], self.rights, until=until)
        prefix = summarize(path)
        self.assertEqual(prefix["status"], "OK")
        self.assertEqual(prefix["days"], [row for row in base["days"] if row["date"] <= until])
        unpaid = next(row for row in prefix["claims"] if row["security_id"] == code(1))
        self.assertEqual((unpaid["end_state"], unpaid["planned_pay_close"], unpaid["pay_close"],
                          unpaid["first_decision_cash_date"]), ("OPEN", "2021-02-08", UNKNOWN, UNKNOWN))
        del path["prefix"]
        undeclared = summarize(path)
        self.assertEqual(undeclared["status"], UNKNOWN)
        self.assertEqual(undeclared["last_confirmed_date"], until)

    def test_unknown_source_stop_before_start_keeps_initial(self):
        path = copy.deepcopy(self.paths["2019"])
        path.update(status=UNKNOWN, days=[], stop_date="2018-12-31", stop_op="decide",
                    issues=[{"key": "decide", "reason": "NO_PROOF"}])
        report = summarize(path)
        self.assertEqual((report["status"], report["initial_nav_micro"], report["year_end_open_micro"],
                          report["confirmed_days"], report["stop_date"]), (UNKNOWN, START_NAV, UNKNOWN, 0, "2018-12-31"))

    def test_derived_qa_rejects_replaced_right_and_duplicate(self):
        for mutation in ("wrong_key", "duplicate"):
            with self.subTest(mutation=mutation):
                path = copy.deepcopy(self.paths["2021"])
                entry = next(row for row in path["days"] if row["date"] == "2021-02-01")
                claims = entry["actions"]["earned"]
                if mutation == "wrong_key":
                    claims[0]["security_id"] = code(12)
                else:
                    claims.append(claims[0].copy())
                report = summarize(path)
                self.assertEqual((report["status"], report["stop_date"], report["last_confirmed_date"]),
                                 ("STOP", "2021-02-01", "2021-01-29"))

    def test_cash_credit_must_equal_actual_payment(self):
        path = copy.deepcopy(self.paths["2019"])
        entry = next(row for row in path["days"] if row["date"] == "2019-02-06")
        entry["day"]["account"]["cash_micro"] += 4_000_000
        entry["day"]["account"]["nav_micro"] += 4_000_000
        report = summarize(path)
        self.assertEqual(report["status"], "STOP")
        self.assertEqual(report["issues"][0]["reason"], "CASH_PAYMENT_MISMATCH")

    def test_window_keeps_august_signal_through_close(self):
        path = copy.deepcopy(self.paths["2021"])
        entry = next(row for row in path["days"] if row["date"] == "2021-08-31")
        self.assertEqual(entry["signal"], "2021-07-30")
        entry["observation"] = {**entry["observation"], "signal": "2021-08-31"}
        report = summarize(path)
        self.assertEqual((report["status"], report["stop_date"], report["issues"][0]["reason"]),
                         ("STOP", "2021-08-31", "OBSERVATION_SIGNAL_MISMATCH"))

    def test_boolean_and_wrong_synthetic_id_are_rejected(self):
        for label in ("bool", "id"):
            with self.subTest(label=label):
                path = copy.deepcopy(self.paths["2019"])
                fields = path["days"][0]["day"]["account"]
                if label == "bool":
                    fields["stock"][code(1)] = True
                else:
                    sid = "CUSIP.XX0000001"
                    fields["stock"][sid] = fields["stock"].pop(code(1))
                    fields["marks_cents"][sid] = fields["marks_cents"].pop(code(1))
                self.assertEqual((summarize(path)["status"], summarize(path)["confirmed_days"]), ("STOP", 0))

    def test_report_and_input_are_json_repeatable(self):
        path = self.paths["2021"]
        before = copy.deepcopy(path)
        result = summarize(path)
        self.assertEqual(path, before)
        self.assertEqual(json.loads(json.dumps(result, allow_nan=False)), result)
        self.assertEqual(summarize(self.paths["2019"]), self.reports["2019"])


if __name__ == "__main__":
    unittest.main()
