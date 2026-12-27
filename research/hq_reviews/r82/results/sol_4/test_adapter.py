import unittest
from copy import deepcopy
from pathlib import Path

from adapter import MODELS, OUTSIDE, calendar_index, process, sale_timeline
from synthetic import YEARS, exercise_year, expected_sale_dates, negative_checks, read_example, tick_checks


ROOT = Path(__file__).resolve().parents[5]


class CloseTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fixtures = {year: read_example(ROOT, year) for year in YEARS}
        cls.results = {year: exercise_year(*cls.fixtures[year], "H") for year in YEARS}

    def test_baselines_and_book_isolation(self):
        for year in YEARS:
            for model in MODELS:
                with self.subTest(year=year, model=model):
                    rows, totals, probes = exercise_year(*self.fixtures[year], model)
                    initial = probes["initial"][0]
                    self.assertEqual(initial["account"]["stock"], {})
                    self.assertEqual(initial["account"]["cash_micro"], 100_000_000_000)
                    self.assertTrue(all(row["model"] == model and row["status"] == "OK" for row in rows))
                    self.assertEqual([len(rows), totals["sessions_without_orders"], totals["required_exits"]], [252, 240, 11])
                    self.assertEqual([totals["bought_shares"], totals["sold_shares"], totals["fees_micro"]], [312, 176, 1_464_000])
                    self.assertEqual(totals["released_micro"], 1_759_472_000)
                    self.assertEqual(totals["proceeds_pending_at_end_micro"], 0)

    def test_legitimate_release_requires_first_open_after_t2(self):
        for year, settlement, opening in (("2019", "2019-02-05", "2019-02-06"), ("2021", "2021-02-03", "2021-02-04")):
            with self.subTest(year=year):
                rows, _, probes = self.results[year]
                by_day = {row["date"]: row for row in rows}
                sale, response = probes["exit"]
                sales = [fill for fill in response["fills"] if fill["filled"] < 0]
                self.assertEqual([(fill["filled"], fill["release"]) for fill in sales], [(-1, opening)] * 16)
                self.assertEqual(sum(row["required_exit"] for row in sales), 1)
                self.assertEqual(by_day[sale["date"]]["sale_settlement"], settlement)
                self.assertEqual(by_day[settlement]["released_micro"], 0)
                self.assertEqual(by_day[settlement]["pending_at_close_micro"], 159_952_000)
                self.assertEqual(by_day[opening]["released_micro"], 159_952_000)
                self.assertEqual(by_day[opening]["pending_at_close_micro"], 0)

    def test_calendars_agree_with_independent_count(self):
        for year, (_, calendar) in self.fixtures.items():
            scope = calendar_index(year, calendar)
            for day in scope["trading"][1:]:
                expected = expected_sale_dates(calendar, day)
                got = sale_timeline(scope, day)
                self.assertEqual((got["settlement_date"], got["release"]), expected, day)
            last_three = [sale_timeline(scope, day) for day in scope["trading"][-3:]]
            self.assertEqual([row["release"] for row in last_three], [OUTSIDE] * 3)
            self.assertEqual(last_three[0]["settlement_date"], scope["last_day"])
            self.assertEqual(last_three[1]["settlement_date"], OUTSIDE)

    def test_ticks_and_unresolved_exit(self):
        for year, (_, _, probes) in self.results.items():
            with self.subTest(year=year):
                ticks = tick_checks(probes)
                self.assertEqual([row["outcome"] for row in ticks], ["FILLED", "FILLED", "LIMIT_REJECT"] * 2)
                refused_buy, refused_sell = ticks[2], ticks[5]
                self.assertEqual((refused_buy["shift_from_close_bp"], refused_sell["shift_from_close_bp"]),
                                 ("10.0000000000", "-10.0000000000"))
                self.assertEqual((refused_sell["available"], refused_sell["fee_micro"], refused_sell["held_after"]), ("", 0, 1))
                self.assertEqual(refused_sell["next_decision_if_exit_unresolved"], "STOP")

    def test_isolated_failures_and_last_confirmed_close(self):
        for year, (_, _, probes) in self.results.items():
            with self.subTest(year=year):
                cases = {row["case"]: row for row in negative_checks(probes)}
                miss = cases["held_quote_missing_after_fill"]
                self.assertEqual(miss["last_confirmed_close"], probes["initial"][0]["date"])
                self.assertEqual(len(miss["state_before"]["stock"]), 16)
                self.assertEqual(set(miss["response"]), {"status", "issues"})
                self.assertEqual(miss["response"]["status"], "UNKNOWN")
                self.assertEqual(cases["required_exit_quote_missing"]["response"]["status"], "UNKNOWN")
                self.assertEqual(cases["request_date_missing"]["response"]["issues"][0]["key"], "date")
                self.assertEqual(cases["sell_above_holdings"]["response"]["status"], "STOP")
                self.assertEqual(cases["unneeded_quote_missing"]["response"]["status"], "OK")

    def test_no_order_needs_held_prices_only(self):
        _, _, probes = self.results["2019"]
        initial = deepcopy(probes["initial"][0])
        initial["orders"], initial["prices_cents"] = [], {}
        self.assertEqual(process(initial), {"status": "OK", "prices_cents": {}, "fills": []})
        post, response = probes["after_fill"]
        self.assertEqual(response["fills"], [])
        self.assertEqual(response["prices_cents"].keys(), post["account"]["stock"].keys())

    def test_positive_account_price_and_prohibited_opening_inputs(self):
        with self.subTest("synthetic marker"):
            request = deepcopy(self.results["2019"][2]["initial"][0])
            request["orders"], request["prices_cents"] = [], {}
            for value in (False, None, 1, "true"):
                request["synthetic"] = value
                self.assertEqual(process(request)["issues"], [{"key": "synthetic", "reason": "SYNTHETIC_INPUT_REQUIRED"}])
        with self.subTest("integer cents"):
            request = deepcopy(self.results["2019"][2]["after_fill"][0])
            issue = min(request["prices_cents"])
            request["prices_cents"][issue] = True
            self.assertEqual(process(request)["issues"], [{"key": f"prices_cents/{issue}", "reason": "INVALID_INTEGER"}])

    def test_other_book_and_non_first_order_are_rejected(self):
        probes = self.results["2021"][2]
        wrong_model = deepcopy(probes["exit"][0])
        wrong_model["model"] = "B"
        self.assertEqual(process(wrong_model)["issues"][0]["reason"], "EXPECTED_PREVIOUS_CLOSE_OF_OWN_BOOK")
        late_order = deepcopy(probes["after_fill"][0])
        late_order["orders"] = probes["initial"][0]["orders"]
        self.assertEqual(process(late_order)["issues"][0]["reason"], "ORDERS_OUTSIDE_FIRST_SESSION")

    def test_selling_above_position_stops_before_reading_prices(self):
        probes = self.results["2021"][2]
        bad = deepcopy(probes["exit"][0])
        order = next(row for row in bad["orders"] if row["required_exit"])
        bad["prices_cents"].clear()
        order["change"] = -1 - order["held"]
        self.assertEqual(process(bad), {"status": "STOP", "issues": [
            {"key": f"orders/{order['security_id']}", "reason": "ZERO_ORDER_OR_SELL_ABOVE_HOLDING"}]})


if __name__ == "__main__":
    unittest.main()
