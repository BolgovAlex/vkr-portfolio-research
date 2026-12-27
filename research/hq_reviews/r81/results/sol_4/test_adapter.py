import json
import unittest
from copy import deepcopy
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from tempfile import TemporaryDirectory

from adapter import calendar_index, process, sale_timeline
from run import CALENDAR, YEARS, analyze, generate, read_inputs, synthetic_year_boundary, table


REPO = next(path for path in Path(__file__).resolve().parents if (path / "research/hq_reviews/r81").is_dir())


class CloseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.summary, cls.examples, cls.probes, cls.tables = analyze(REPO)
        cls.opening = cls.examples[0]["request"]
        cls.mixed = cls.examples[3]["request"]
        inputs, _ = read_inputs(REPO)
        calendar = table(inputs[CALENDAR])
        cls.calendars = {year: [row for row in calendar if row["year"] == year] for year in YEARS}

    def test_examples_are_synthetic_and_agree_with_r58(self):
        self.assertEqual([(row["case"], row["model"], row["op"]) for row in self.examples],
                         [(case, model, "close") for case in (1, 2) for model in ("H", "B", "M")])
        self.assertTrue(all(row["matched_r58"] for row in self.summary["r58_agreement"]))
        for row in self.examples:
            request, output = row["request"], row["response"]
            snapshot = deepcopy(request)
            self.assertIs(request["synthetic"], True)
            self.assertEqual(process(request), output)
            self.assertEqual(request, snapshot)
        buy, sale = self.examples[3]["response"]["fills"]
        self.assertEqual((buy["filled"], buy["price_cents"], buy["fee_micro"], buy["release"]), (9, 1050, 28350, None))
        self.assertEqual((sale["filled"], sale["price_cents"], sale["fee_micro"], sale["release"]), (-10, 951, 28530, "2019-02-06"))
        self.assertEqual(len(self.examples[3]["response"]["prices_cents"]), 2)

    def test_touch_and_neighbor_for_both_sides(self):
        success = self.probes["sell_at_limit"]["response"]
        self.assertEqual((success["fills"][1]["price_cents"], success["fills"][1]["filled"], success["fills"][1]["fee_micro"]),
                         (950, -10, 28_500))
        denied_buy = self.probes["buy_next_tick"]["response"]["fills"][0]
        denied_sell = self.probes["mandatory_exit_refusal"]["response"]["fills"][1]
        self.assertEqual((denied_buy["price_cents"], denied_buy["filled"], denied_buy["fee_micro"], denied_buy["release"]),
                         (1051, 0, 0, None))
        self.assertEqual((denied_sell["price_cents"], denied_sell["filled"], denied_sell["fee_micro"], denied_sell["release"]),
                         (949, 0, 0, None))
        self.assertIs(denied_sell["required_exit"], True)

    def test_missing_quote_is_unknown_and_admits_no_partial_result(self):
        for check in ("absent_price_of_held_without_own_order", "absent_price_with_orders"):
            result = self.probes[check]["response"]
            self.assertEqual(result["status"], "UNKNOWN")
            self.assertEqual(result["issues"], [{"key": "prices_cents/CUSIP.ZZ0000017", "reason": "CLOSE_PRICE_MISSING"}])
            self.assertEqual(set(result), {"status", "issues"})

    def test_own_date_and_first_session_guard(self):
        for label in ("stale_signal", "future_signal", "later_session_orders", "mixed_calendar", "future_quote_payload",
                      "no_account_transfer_over_new_year"):
            self.assertEqual(self.probes[label]["response"]["status"], "STOP")
        request = deepcopy(self.mixed)
        request["date"] = "2019-02-28"
        request["account"]["date"] = "2019-02-27"
        request["orders"] = []
        self.assertEqual(process(request)["status"], "OK")
        request["signal"] = "2019-02-28"
        self.assertEqual(process(request)["issues"][0]["reason"], "STALE_OR_FUTURE_SIGNAL")

    def test_account_and_integer_guards(self):
        for label in ("sell_above_holdings", "invalid_nav", "duplicate_order", "bad_2021_initial_account", "synthetic_guard"):
            self.assertEqual(self.probes[label]["response"]["status"], "STOP")
        for name in ("separate_2021_initial_account", "separate_2020_initial_account"):
            self.assertEqual(self.probes[name]["response"]["status"], "OK")
        request = deepcopy(self.mixed)
        code = request["orders"][0]["security_id"]
        request["prices_cents"][code] = True
        self.assertEqual(process(request)["issues"][0]["reason"], "INVALID_INTEGER")
        request = deepcopy(self.mixed)
        request["account"]["rights"][0]["origin"] = "2018-12-28"
        self.assertEqual(process(request)["issues"][0]["reason"], "FUTURE_OUTSIDE_OR_DUPLICATE_ORIGIN")

    def test_pending_sale_and_claim_do_not_fund_existing_buy_orders(self):
        self.assertEqual(self.probes["current_proceeds_cannot_fund_buy"]["response"]["status"], "STOP")
        request = deepcopy(self.mixed)
        self.assertEqual(request["orders"][1]["held"], 10)
        account = request["account"]
        account["cash_micro"] = 1_000_000
        account["unsettled"] = [{"security_id": "CUSIP.ZZ0000018", "origin": "2019-01-29", "release": "2019-02-01",
                                  "amount_micro": 99_000_000}]
        result = process(request)
        self.assertEqual(result["issues"], [{"key": "orders/reserve_micro", "reason": "INSUFFICIENT_SIGNAL_CASH"}])
        self.assertNotIn("fills", result)

    def test_tail_and_settlement_calendar(self):
        before_end = self.probes["late_sale_T2_inside_release_outside"]
        last_day = self.probes["late_sale_T2_outside"]
        self.assertEqual((before_end["timeline"]["settlement_date"], before_end["response"]["fills"][0]["release"]),
                         ("2020-12-30", "OUTSIDE"))
        self.assertEqual((last_day["timeline"]["settlement_date"], last_day["response"]["fills"][0]["release"]),
                         ("OUTSIDE", "OUTSIDE"))
        self.assertEqual((last_day["timeline"]["lower_bound_days"], last_day["timeline"]["lower_bound_sessions"]), (3, 1))
        scope = calendar_index("2020", self.calendars["2020"])
        time = sale_timeline(scope, "2020-11-10")
        self.assertEqual((time["settlement_date"], time["release"], time["elapsed_days"], time["elapsed_sessions"]),
                         ("2020-11-13", "2020-11-16", 6, 4))
        broken = list(self.calendars["2020"])
        del broken[5]
        with self.assertRaisesRegex(ValueError, "пропущен"):
            calendar_index("2020", broken)
        request = synthetic_year_boundary(self.calendars, "2021-12-30")
        self.assertEqual(process(request)["fills"][0]["release"], "OUTSIDE")

    def test_adapter_loads_as_standalone_file(self):
        spec = spec_from_file_location("r81_isolated_close", Path(__file__).with_name("adapter.py"))
        assert spec is not None and spec.loader is not None
        module = module_from_spec(spec)
        spec.loader.exec_module(module)
        self.assertEqual(module.process(self.opening, work=None), process(self.opening))
        self.assertEqual(self.probes["known_calendar_without_future_quotes"]["response"], process(self.opening))

    def test_static_scope_and_witness_units(self):
        by_year = self.summary["static"]["by_year"]
        self.assertEqual([(by_year[y]["transitions"], by_year[y]["release_in_start_dates"], by_year[y]["release_outside_dates"]) for y in YEARS],
                         [(252, 249, 3)] * 3)
        self.assertEqual(sum(row["release_vs_third_trading_different_dates"] for row in by_year.values()), 12)
        self.assertEqual(sum(row["unknown_prices"] for row in by_year.values()), 20)
        diff = self.summary["static"]["witnesses"]["2020"]["settlement_difference"]
        self.assertEqual((diff["fee_micro"], diff["net_micro"], diff["usd_days_micro"]), (8655, 28_841_345, 173_048_070))
        self.assertTrue(all("fills" not in row for row in self.tables["one_share_2020.csv"]))


class InputStopTest(unittest.TestCase):
    def test_missing_manifest_produces_scoped_stop(self):
        with TemporaryDirectory() as repo, TemporaryDirectory() as target:
            with self.assertRaisesRegex(ValueError, "sol_4.sha256"):
                generate(Path(repo), Path(target))
            saved = json.loads((Path(target) / "summary.json").read_bytes())
            self.assertEqual((saved["input_status"], saved["dependent_results"]), ("STOP", "UNKNOWN"))


if __name__ == "__main__":
    unittest.main()
