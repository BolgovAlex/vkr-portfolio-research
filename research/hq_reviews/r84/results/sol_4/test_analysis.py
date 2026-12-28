import csv
import json
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path

from analysis import summarize
from probes import HIGH, LOW, OTHER, _next_read, fixed_path, load_module, tick_witnesses
from run import HQ, YEARS, read_calendar, run


ROOT = Path(__file__).resolve().parents[5]


class AnalysisTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        rows = read_calendar(ROOT)
        cls.calendars = {year: [row for row in rows if row["year"] == year] for year in YEARS}
        cls.examples = {year: json.loads((ROOT / HQ / f"r84/shared/control_{year}.json").read_bytes()) for year in YEARS}
        cls.close = staticmethod(load_module("test_r84_sol4_close", ROOT / HQ / "r83/results/sol_4/adapter.py").process)

    def example(self, year="2019", variant="reversed_limits", model="H"):
        return fixed_path(self.examples[year], self.calendars[year], self.close, variant, model)

    def test_exact_thresholds_and_side_attribution_on_both_calendars(self):
        for year in YEARS:
            with self.subTest(year=year):
                path, requests = self.example(year)
                report = summarize(path)
                self.assertEqual(report["status"], "OK")
                self.assertFalse(report["full_calendar"])
                self.assertEqual((report["gross_micro"], report["fees_micro"]), (4_400_000_000, 1_320_000))
                first = report["first_refusal"]
                self.assertEqual([first[key]["bp"] for key in ("any", "buy", "sell", "required_exit")], ["25/2"] * 3 + ["30"])
                self.assertEqual([(key["side"], key["security_id"]) for key in first["any"]["keys"]], [("buy", HIGH), ("sell", HIGH)])
                self.assertEqual(first["required_exit"]["keys"][0]["security_id"], LOW)
                stress = report["loss_before_first_refusal"]
                self.assertEqual((stress["attaining_shift_bp"], stress["total_loss_micro"], stress["total_loss_bp_of_initial_nav"]),
                                 ("10", 4_400_360, "110009/250000"))
                self.assertEqual(stress["sides"]["buy"], {"price_loss_micro": 2_800_000, "fee_change_micro": 840, "total_loss_micro": 2_800_840})
                self.assertEqual(stress["sides"]["sell"], {"price_loss_micro": 1_600_000, "fee_change_micro": -480, "total_loss_micro": 1_599_520})
                self.assertTrue(all(row["remaining_reserve_micro"] >= 0 for row in stress["buy_reserve_by_date"]))
                witnesses = tick_witnesses(report, requests, self.close)
                claimed = [row for row in witnesses if row["probe"] == "common_first_refusal" and not row["filled"]]
                self.assertEqual({row["security_id"] for row in claimed}, {HIGH})
                self.assertEqual(len(claimed), 2)
                mid = [row for row in witnesses if row["probe"] == "above_continuous_limit" and row["security_id"] == HIGH]
                self.assertEqual([(row["input_shift_bp"], row["shifted_price_cents"], row["filled"]) for row in mid],
                                 [("45/4", 4004, 60), ("45/4", 3996, -30)])

    def test_cent_order_reversed_with_basis_points_for_each_side(self):
        report = summarize(self.example()[0])
        for side in ("buy", "sell"):
            selected = {row["security_id"]: row for row in report["orders"] if row["side"] == side and row["filled"]}
            low, high = selected[LOW], selected[HIGH]
            self.assertEqual((low["margin_cents"], high["margin_cents"]), (2, 4))
            self.assertEqual((low["unrounded_headroom_bp"], high["unrounded_headroom_bp"]), ("20", "10"))
            self.assertEqual((low["first_refusal_bp"], high["first_refusal_bp"]), ("30", "25/2"))

    def test_existing_refusals_distinct_from_no_orders_or_new_refusals(self):
        for variant, expected in (("no_orders", "NO_ORDERS"), ("existing_refusals_only", "NO_ACCEPTED_ORDERS")):
            with self.subTest(variant=variant):
                report = summarize(self.example(variant=variant)[0])
                self.assertEqual(report["first_refusal"]["any"], {"status": expected, "bp": None, "keys": []})
                self.assertIsNone(report["loss_before_first_refusal"])
        report = summarize(self.example(variant="required_exit_refused")[0])
        self.assertEqual(report["first_refusal"]["required_exit"]["status"], "NO_ACCEPTED_ORDERS")
        refused = {row["security_id"]: row for row in report["orders"] if not row["filled"]}
        self.assertEqual((refused[LOW]["already_refused_close_cents"], refused[LOW]["already_refused_overrun_bp"],
                          refused[LOW]["fee_micro"], refused[LOW]["release"]), (1000, "10", 0, None))
        self.assertEqual(refused[OTHER]["refused_notional_at_close_micro"], 200_000_000)
        self.assertEqual(report["first_refusal"]["any"]["bp"], "25/2")

    def test_stop_and_unknown_preserve_confirmed_prefix(self):
        for year, last in (("2019", "2019-01-31"), ("2021", "2021-01-29")):
            for variant, status, reason in (("missing_close", "UNKNOWN", "CLOSE_PRICE_MISSING"),
                                            ("oversell", "STOP", "ZERO_ORDER_OR_SELL_ABOVE_HOLDING")):
                with self.subTest(year=year, variant=variant):
                    report = summarize(self.example(year, variant)[0])
                    self.assertEqual((report["status"], report["last_confirmed"], report["stop_date"], report["stop_op"]),
                                     (status, last, f"{year}-02-01", "close"))
                    self.assertEqual(report["issues"][0]["reason"], reason)
                    self.assertEqual(report["gross_micro"], 2_800_000_000)
                    self.assertEqual(report["first_refusal"]["required_exit"]["status"], "NO_ORDERS")

    def test_missing_necessary_field_is_unknown_without_partial_analysis(self):
        path, _ = self.example()
        del path["days"][0]["close"]["prices_cents"][LOW]
        got = summarize(path)
        self.assertEqual(got, {"status": "UNKNOWN", "last_confirmed": "2018-12-31", "issues": [
            {"key": f"path/days/0/close/prices_cents/{LOW}", "reason": "REQUIRED_FIELD_MISSING"}]})

    def test_validate_one_fill_for_every_order_and_no_duplicates(self):
        path, _ = self.example()
        broken = deepcopy(path)
        missing = broken["days"][0]["close"]["fills"].pop()
        response = summarize(broken)
        self.assertEqual(response["status"], "UNKNOWN")
        self.assertEqual(response["issues"][0]["key"], f"path/days/0/close/fills/{missing['security_id']}")
        broken = deepcopy(path)
        fills = broken["days"][0]["close"]["fills"]
        fills.append(fills[0])
        self.assertEqual(summarize(broken)["issues"][0]["reason"], "DUPLICATE_SECURITY")
        broken = deepcopy(path)
        broken["days"][0]["close"]["fills"][0]["fee_micro"] += 1
        self.assertEqual(summarize(broken)["issues"][0]["reason"], "FILL_CONTRADICTS_LIMIT_PRICE_OR_FEE")

    def test_reserve_and_limit_evaluated_independently(self):
        path, _ = self.example()
        day = path["days"][0]
        day["reserve_micro"] -= 1
        failure = summarize(path)
        self.assertEqual(failure["status"], "STOP")
        self.assertEqual(failure["issues"][0]["reason"], "BUY_RESERVE_NOT_COVERED")
        self.assertTrue(all(row["filled"] > 0 for row in day["close"]["fills"]))

    def reserve_case(self, paid_at_close, year="2019"):
        path, requests = self.example(year)
        execution_date = f"{year}-02-01"
        index = next(i for i, row in enumerate(path["days"]) if row["date"] == execution_date)
        previous = path["days"][index - 1]["day"]["account"]
        previous["nav_micro"] += 60_028_012_000 - previous["cash_micro"]
        previous["cash_micro"] = 60_028_012_000
        previous["paid_at_close"] = paid_at_close
        orders = deepcopy(requests[execution_date]["orders"])
        buy = next(row for row in orders if row["security_id"] == OTHER)
        buy.update(change=2010, limit_cents=1050)
        request = requests[execution_date] | {"account": previous, "orders": orders}
        close = self.close(request)
        self.assertEqual(close["status"], "OK")
        path["days"] = path["days"][:index + 1]
        path["days"][-1].update(orders=orders, reserve_micro=21_111_331_500, close=close,
                                day=_next_read(previous, close, execution_date))
        return path

    def test_paid_at_close_reserve_covers_exact_cash_and_rejects_one_micro_short(self):
        for year, last_before in (("2019", "2019-01-31"), ("2021", "2021-01-29")):
            with self.subTest(year=year):
                paid = [{"amount_micro": 19_000_000_000}, {"amount_micro": 19_916_680_500}]
                exact = summarize(self.reserve_case(paid, year))
                self.assertEqual(exact["status"], "OK")
                last = exact["days"][-1]
                self.assertEqual(last["prior_cash_micro"], 60_028_012_000)
                self.assertEqual(last["reserve_micro"], 21_111_331_500)
                paid[-1]["amount_micro"] += 1
                short = summarize(self.reserve_case(paid, year))
                self.assertEqual(short["status"], "STOP")
                self.assertEqual(short["last_confirmed"], last_before)
                self.assertEqual(short["issues"][0]["reason"], "BUY_RESERVE_NOT_COVERED")
                self.assertTrue(short["issues"][0]["key"].endswith("/reserve_micro"))
                self.assertEqual((last["paid_at_close_micro"], last["decision_cash_micro"]), (38_916_680_500, 21_111_331_500))

    def test_paid_at_close_missing_and_malformed_amounts_are_distinct(self):
        for payments, status, reason, key in (
            (None, "UNKNOWN", "REQUIRED_FIELD_MISSING", "/paid_at_close"),
            ([{}], "UNKNOWN", "REQUIRED_FIELD_MISSING", "/paid_at_close/0/amount_micro"),
            ([{"amount_micro": "UNKNOWN"}], "UNKNOWN", "REQUIRED_FIELD_MISSING", "/paid_at_close/0/amount_micro"),
            ({"amount_micro": 1}, "STOP", "EXPECTED_LIST", "/paid_at_close"),
            ([{"amount_micro": True}], "STOP", "INVALID_INTEGER", "/paid_at_close/0/amount_micro"),
            ([{"amount_micro": -1}], "STOP", "INVALID_INTEGER", "/paid_at_close/0/amount_micro"),
            ([{"amount_micro": 60_028_012_001}], "STOP", "PAID_AT_CLOSE_EXCEEDS_CASH", "/paid_at_close"),
        ):
            with self.subTest(payments=payments):
                got = summarize(self.reserve_case(payments))
                self.assertEqual(got["status"], status)
                self.assertEqual(got["issues"][0]["reason"], reason)
                self.assertTrue(got["issues"][0]["key"].endswith(key))
        for payments in ([], [{"amount_micro": 0}]):
            got = summarize(self.reserve_case(payments))
            self.assertEqual(got["status"], "OK")
            self.assertEqual(got["days"][-1]["decision_cash_micro"], 60_028_012_000)

    def test_release_and_daily_account_validate_without_refilling(self):
        path, _ = self.example()
        rollover = next(row for row in path["days"] if row["date"] == "2019-02-01")
        release = next(row for row in rollover["close"]["fills"] if row["required_exit"])
        self.assertEqual(release["release"], "2019-02-06")
        release["release"] = "2019-02-05"
        failure = summarize(path)
        self.assertEqual(failure["last_confirmed"], "2019-01-31")
        self.assertTrue(failure["issues"][0]["key"].endswith("/release"))

    def test_positive_price_domain_for_a_sell_at_one_cent_limit(self):
        path, _ = self.example()
        rollover = next(row for row in path["days"] if row["date"] == "2019-02-01")
        exit_order = next(row for row in rollover["orders"] if row["required_exit"])
        exit_order["limit_cents"] = 1
        report = summarize(path)
        self.assertEqual(report["status"], "OK")
        self.assertEqual(report["first_refusal"]["required_exit"], {"status": "NO_POSITIVE_REFUSAL_PRICE", "bp": None, "keys": []})
        self.assertEqual(report["common_shift_bp_upper_exclusive"], "10000")

    def test_transitions_are_contiguous_and_accounts_isolated(self):
        path, _ = self.example("2021", model="M")
        snapshot = deepcopy(path)
        full = summarize(path)
        self.assertEqual(full, summarize(path))
        self.assertEqual(path, snapshot)
        broken = deepcopy(path)
        broken["days"].pop(1)
        report = summarize(broken)
        self.assertEqual((report["status"], report["last_confirmed"]), ("STOP", "2021-01-04"))
        with_other_book = deepcopy(path)
        with_other_book["days"][0]["day"]["account"]["model"] = "B"
        self.assertEqual(summarize(with_other_book)["issues"][0]["reason"], "WRONG_ACCOUNT_OR_DATE")

    def test_outputs_contain_both_calendars_and_source_failures(self):
        with tempfile.TemporaryDirectory() as work:
            target = Path(work) / "out"
            run(ROOT, target)
            with (target / "cases.csv").open(newline="") as handle:
                cases = list(csv.DictReader(handle))
            self.assertEqual(len(cases), 14)
            self.assertEqual({row["year"] for row in cases}, set(YEARS))
            self.assertEqual({row["status"] for row in cases}, {"OK", "STOP", "UNKNOWN"})
            with (target / "ticks.csv").open(newline="") as handle:
                ticks = list(csv.DictReader(handle))
            self.assertEqual(len(ticks), 80)
            chapter = (target / "section.md").read_text()
            self.assertIn("4,40036 USD", chapter)
            self.assertIn("12,50", chapter)


if __name__ == "__main__":
    unittest.main()
