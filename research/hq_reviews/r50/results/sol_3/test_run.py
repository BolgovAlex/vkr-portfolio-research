import unittest

from run import (
    END, HERE, JAN_END, JOIN, MODELS, PERIODS, Receipt, Sources, build_claims, channel_delay, exclusion_limits,
    liquidity_tables, load_levels, load_reserves, load_trades, reconcile_days, rights_tables, sensitivity_tables,
)

ROOT = HERE.parents[4]


class R50Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.sources = Sources(ROOT)
        cls.levels, cls.dates, cls.r33 = load_levels(cls.sources)
        cls.trades = load_trades(cls.sources)
        cls.claims = build_claims(cls.sources, cls.trades, cls.dates)
        cls.daily, cls.sales = reconcile_days(cls.claims, cls.trades, cls.levels, cls.dates, cls.r33)

    def test_rights_before_execution_and_carried_once(self):
        self.assertEqual(len(self.claims), 36)
        self.assertEqual(len(self.daily), 123)
        self.assertEqual(len({(c.model, c.event_key) for c in self.claims}), 36)
        for model in MODELS:
            source = [c for c in self.claims if c.model == model]
            same_day = next(c for c in source if c.ex == "2020-01-02")
            self.assertEqual((same_day.quantity, same_day.amount, same_day.paid), (0, 0, "2020-01-24"))
            self.assertEqual({c.ex for c in source if c.linked}, {"2020-01-30", "2020-01-31"})
            self.assertEqual(len([c for c in source if c.ex > JOIN]), 7)
            bridge = next(r for r in self.daily if r["model"] == model and r["date"] == JOIN)
            self.assertEqual(bridge["granted_count"], 0)
            self.assertEqual(bridge["open_rights_count"], 2)

        b_fe = next(c for c in self.claims if c.model == "B" and c.sid == "CUSIP.337932107")
        self.assertEqual((b_fe.amount, b_fe.planned, b_fe.paid), (0, "2020-03-01", ""))
        h_paid = next(r for r in self.daily if r["model"] == "H" and r["date"] == "2020-02-20")
        self.assertEqual((h_paid["grants_micro"], h_paid["payments_micro"]), (0, 71_920_000))

    def test_period_rights_reconcile_separate_cash_flows(self):
        _, records = rights_tables(self.claims, self.levels)
        expected = {
            ("WHOLE", "H"): (257_420_000, 171_120_000),
            ("WHOLE", "B"): (116_770_000, 93_020_000),
            ("WHOLE", "M"): (255_370_000, 172_970_000),
            ("FEB", "H"): (86_300_000, 150_640_000),
        }
        for row in records:
            key = row["period"], row["model"]
            if key in expected:
                self.assertEqual((row["grants_micro"], row["paid_conditional_micro"]), expected[key])
            self.assertEqual(row["open_at_start_micro"] + row["grants_micro"] - row["paid_conditional_micro"],
                             row["open_at_end_micro"])
        for model in MODELS:
            for date in self.dates:
                moved = sum(c.amount for c in self.claims if c.model == model and c.paid and c.paid <= date)
                delayed_rights = sum(c.amount for c in self.claims if c.model == model and c.ex <= date)
                level = self.levels[model, date]
                self.assertEqual(level.cash - moved + delayed_rights + level.equity + level.pending, level.nav)

    def test_liquidity_uses_r25_limits_and_r44_preflight(self):
        self.assertEqual(len(self.sales), 14)
        self.assertEqual({(r.due, r.date) for r in self.sales}, {("2020-02-05", "2020-02-06")})
        reserves = load_reserves(self.sources, self.levels)
        rows, _ = liquidity_tables(self.claims, self.sales, self.levels, self.dates, reserves)
        cutoff = {(row["model"], row["signal"]): row for row in rows}
        self.assertEqual(cutoff["H", JAN_END]["limit_buy_reserve_micro"], 20_879_091_849)
        self.assertEqual(cutoff["H", END]["limit_buy_reserve_micro"], 40_147_790_725)
        for model, minimum in (("B", 414_642_588), ("H", 437_621_623), ("M", 386_151_925)):
            self.assertEqual(cutoff[model, JAN_END]["sale_credited_micro"], 0)
            self.assertEqual(cutoff[model, JAN_END]["dividend_credited_micro"], 20_480_000)
            self.assertGreater(cutoff[model, JAN_END]["dividend_free_after_all_delayed_micro"], 0)
            end = cutoff[model, END]
            self.assertGreater(end["dividend_free_after_all_delayed_micro"], 0)
            self.assertLess(end["sale_free_after_all_delayed_micro"], 0)
            self.assertEqual(end["sale_first_partial_withheld_micro"], minimum)
            self.assertEqual(end["sale_min_delayed_receipts"], 1)
            self.assertEqual(end["sale_first_uniform_delay_sessions"], 16)

    def test_first_deficit_is_strict_and_tracks_number_of_receipts(self):
        steps = {"a": 0, "b": 1, "c": 2}
        two = [Receipt("H", "A", "DIVIDEND", "a", 400, "a"), Receipt("H", "B", "DIVIDEND", "b", 400, "b")]
        no_breach = channel_delay(two, 800, "c", steps)
        self.assertEqual(no_breach["free_after_all_delayed_micro"], 0)
        self.assertIsNone(no_breach["first_partial_withheld_micro"])
        three = two + [Receipt("H", "C", "DIVIDEND", "c", 1, "c")]
        breach = channel_delay(three, 800, "c", steps)
        self.assertEqual(breach["first_partial_withheld_micro"], 801)
        self.assertEqual(breach["min_delayed_receipts"], 3)
        self.assertEqual(breach["min_count_witness_keys"], "A|B|C")
        self.assertEqual(breach["first_uniform_delay_sessions"], 3)

    def test_sensitivity_bounds_match_signed_amounts_and_jan_witnesses(self):
        results = sensitivity_tables(self.claims, self.levels)
        self.assertEqual(len(results), 9)
        for row in results:
            start, end = PERIODS[row["period"]]
            left, right = row["pair"].split("-")
            left_amount = {c.event_key: c.amount for c in self.claims if c.model == left and start < c.ex <= end}
            right_amount = {c.event_key: c.amount for c in self.claims if c.model == right and start < c.ex <= end}
            impacts = [value - right_amount[key] for key, value in left_amount.items()]
            base = row["base_gain_gap_micro"]
            self.assertEqual(row["min_adjusted_gain_gap_micro"], base - sum(v for v in impacts if v > 0))
            self.assertEqual(row["max_adjusted_gain_gap_micro"], base - sum(v for v in impacts if v < 0))
            self.assertEqual(row["delayed_payments_only_gain_gap_micro"], base)
            if row["period"] == "JAN" and left == "B":
                self.assertEqual(row["reversal_min_keys"], 1)
                self.assertEqual(row["reversal_excluded_keys"], "2020-01-09/CUSIP.92343V104")
                self.assertEqual(row["reversal_gain_gap_micro"], 45_388_542 if right == "H" else 67_125_453)
            else:
                self.assertEqual(row["reversal_status"], "IMPOSSIBLE")

    def test_exact_tie_is_distinct_from_reversal(self):
        reversed_without_tie = exclusion_limits(10, {"A": 6, "B": 5})
        self.assertEqual(reversed_without_tie["reversal_min_keys"], 2)
        self.assertEqual(reversed_without_tie["reversal_gain_gap_micro"], -1)
        self.assertEqual(reversed_without_tie["equality_status"], "IMPOSSIBLE")
        tie_and_reversal = exclusion_limits(10, {"A": 10, "B": 11})
        self.assertEqual(tie_and_reversal["equality_excluded_keys"], "A")
        self.assertEqual(tie_and_reversal["reversal_excluded_keys"], "B")


if __name__ == "__main__":
    unittest.main()
